use std::{
    collections::HashMap,
    env,
    sync::Arc,
    time::{Duration, Instant},
};

use chrono::{Local, Utc};
use serde::Serialize;
use sqlx::PgPool;
use sysinfo::{Networks, Pid, ProcessesToUpdate, System};
use tokio::{
    sync::{Mutex, mpsc, watch},
    task::JoinHandle,
    time,
};
use uuid::Uuid;
use windows_sys::Win32::{
    Storage::FileSystem::GetDiskFreeSpaceExW,
    System::{
        Power::{GetSystemPowerStatus, SYSTEM_POWER_STATUS},
        SystemInformation::GetTickCount,
    },
    UI::{
        Input::KeyboardAndMouse::{GetLastInputInfo, LASTINPUTINFO},
        WindowsAndMessaging::{GetForegroundWindow, GetWindowThreadProcessId},
    },
};

const IDLE_TIMEOUT: u32 = 60_000;
const HEARTBEAT_TIMEOUT: Duration = Duration::from_secs(120);
const POLL_INTERVAL: Duration = Duration::from_secs(2);
const APP_FLUSH_INTERVAL: Duration = Duration::from_secs(15);
const SAMPLE_INTERVAL: Duration = Duration::from_secs(60);

#[derive(Clone)]
pub struct MonitorManager {
    pool: PgPool,
    active: Arc<Mutex<Option<RunningMonitor>>>,
}

struct RunningMonitor {
    user_id: i64,
    session_id: String,
    state: Arc<Mutex<MonitorState>>,
    stop: watch::Sender<bool>,
    domains: mpsc::Sender<String>,
    task: JoinHandle<()>,
}

#[derive(Default)]
struct MonitorState {
    active: bool,
    active_app: Option<String>,
    metrics: Option<SystemMetrics>,
    last_heartbeat: Option<Instant>,
    error: Option<String>,
}

#[derive(Clone, Serialize)]
struct SystemMetrics {
    cpu_percent: f32,
    memory_percent: f32,
    memory_used_bytes: u64,
    memory_total_bytes: u64,
    battery_percent: Option<f32>,
    battery_plugged: Option<bool>,
    disk_used_bytes: u64,
    disk_total_bytes: u64,
    #[serde(skip)]
    network_sent_total: u64,
    #[serde(skip)]
    network_received_total: u64,
}

impl MonitorManager {
    pub fn new(pool: PgPool) -> Self {
        Self {
            pool,
            active: Arc::new(Mutex::new(None)),
        }
    }

    pub async fn start(&self, user_id: i64) -> Result<serde_json::Value, String> {
        let mut active = self.active.lock().await;
        if let Some(worker) = active.as_ref() {
            if !worker.task.is_finished() {
                if worker.user_id != user_id {
                    return Err("Another account is already tracking on this device".to_owned());
                }
                return Ok(status_json(worker).await);
            }
            *active = None;
        }

        if !cfg!(target_os = "windows") {
            return Err("Usage monitoring is supported only on Windows".to_owned());
        }
        let device_id = env::var("COMPUTERNAME").unwrap_or_else(|_| "Windows device".to_owned());
        let session_id = Uuid::new_v4().simple().to_string();
        let mut tx = self.pool.begin().await.map_err(database_error)?;
        sqlx::query("INSERT INTO tracker_devices (user_id,device_id,hostname,os_name,os_release,os_version,processor) VALUES ($1,$2,$2,'Windows',COALESCE(NULLIF($3,''),'Windows'),COALESCE(NULLIF($4,''),'Windows'),COALESCE(NULLIF($5,''),'unknown')) ON CONFLICT (user_id,device_id) DO UPDATE SET hostname=EXCLUDED.hostname,os_name=EXCLUDED.os_name,os_release=EXCLUDED.os_release,os_version=EXCLUDED.os_version,processor=EXCLUDED.processor,updated_at=NOW()")
            .bind(user_id)
            .bind(&device_id)
            .bind(env::var("OS").unwrap_or_default())
            .bind("Windows")
            .bind(env::var("PROCESSOR_IDENTIFIER").unwrap_or_default())
            .execute(&mut *tx)
            .await
            .map_err(database_error)?;
        sqlx::query("UPDATE tracker_sessions SET ended_at=NOW(),status='interrupted' WHERE user_id=$1 AND device_id=$2 AND status='active'")
            .bind(user_id)
            .bind(&device_id)
            .execute(&mut *tx)
            .await
            .map_err(database_error)?;
        sqlx::query("INSERT INTO tracker_sessions (session_id,user_id,device_id,status) VALUES ($1,$2,$3,'active')")
            .bind(&session_id)
            .bind(user_id)
            .bind(&device_id)
            .execute(&mut *tx)
            .await
            .map_err(database_error)?;
        sqlx::query("INSERT INTO tracker_activity_events (user_id,device_id,session_id,event_day,event_type) VALUES ($1,$2,$3,$4,'session_started')")
            .bind(user_id)
            .bind(&device_id)
            .bind(&session_id)
            .bind(Local::now().date_naive())
            .execute(&mut *tx)
            .await
            .map_err(database_error)?;
        tx.commit().await.map_err(database_error)?;

        let (stop, stop_rx) = watch::channel(false);
        let (domains, domain_rx) = mpsc::channel(64);
        let state = Arc::new(Mutex::new(MonitorState {
            active: true,
            last_heartbeat: Some(Instant::now()),
            ..MonitorState::default()
        }));
        let task_state = state.clone();
        let pool = self.pool.clone();
        let task_device_id = device_id.clone();
        let task_session_id = session_id.clone();
        let task = tokio::spawn(async move {
            let result = run_monitor(
                pool.clone(),
                user_id,
                task_device_id.clone(),
                task_session_id.clone(),
                stop_rx,
                domain_rx,
                task_state.clone(),
            )
            .await;
            let end_status = if result.is_ok() {
                "completed"
            } else {
                "interrupted"
            };
            if let Err(error) = sqlx::query("UPDATE tracker_sessions SET ended_at=NOW(),status=$1 WHERE session_id=$2 AND user_id=$3 AND device_id=$4 AND status='active'")
                .bind(end_status)
                .bind(&task_session_id)
                .bind(user_id)
                .bind(&task_device_id)
                .execute(&pool)
                .await
            {
                eprintln!("Could not close tracking session: {error}");
            }
            if let Err(error) = sqlx::query("INSERT INTO tracker_activity_events (user_id,device_id,session_id,event_day,event_type) VALUES ($1,$2,$3,$4,'session_ended')")
                .bind(user_id)
                .bind(&task_device_id)
                .bind(&task_session_id)
                .bind(Local::now().date_naive())
                .execute(&pool)
                .await
            {
                eprintln!("Could not record tracking end event: {error}");
            }
            let mut state = task_state.lock().await;
            state.active = false;
            if let Err(error) = result {
                state.error = Some(error);
            }
        });

        *active = Some(RunningMonitor {
            user_id,
            session_id,
            state,
            stop,
            domains,
            task,
        });
        Ok(status_json(active.as_ref().expect("monitor was inserted")).await)
    }

    pub async fn stop(&self, user_id: i64) -> Result<bool, String> {
        let mut active = self.active.lock().await;
        let Some(worker) = active.as_ref() else {
            return Ok(false);
        };
        if worker.user_id != user_id {
            return Ok(false);
        }
        let worker = active.take().expect("monitor exists");
        let _ = worker.stop.send(true);
        drop(active);
        tokio::time::timeout(Duration::from_secs(8), worker.task)
            .await
            .map_err(|_| "Windows monitoring did not stop in time".to_owned())?
            .map_err(|error| format!("Monitoring task failed: {error}"))?;
        Ok(true)
    }

    pub async fn submit_domain(&self, domain: String) -> bool {
        let active = self.active.lock().await;
        if let Some(worker) = active.as_ref().filter(|worker| !worker.task.is_finished()) {
            let state = worker.state.lock().await;
            return state.active && worker.domains.try_send(domain).is_ok();
        }
        false
    }

    pub async fn heartbeat(&self, user_id: i64) -> serde_json::Value {
        let active = self.active.lock().await;
        let Some(worker) = active.as_ref().filter(|worker| worker.user_id == user_id) else {
            return inactive_status();
        };
        if worker.task.is_finished() {
            return status_json(worker).await;
        }
        worker.state.lock().await.last_heartbeat = Some(Instant::now());
        status_json(worker).await
    }

    pub async fn status(&self, user_id: i64) -> serde_json::Value {
        let active = self.active.lock().await;
        if let Some(worker) = active.as_ref().filter(|worker| worker.user_id == user_id) {
            status_json(worker).await
        } else {
            inactive_status()
        }
    }

    pub async fn shutdown(&self) {
        let user_id = self.active.lock().await.as_ref().map(|worker| worker.user_id);
        if let Some(user_id) = user_id {
            if let Err(error) = self.stop(user_id).await {
                eprintln!("Could not stop monitor cleanly: {error}");
            }
        }
    }
}

fn inactive_status() -> serde_json::Value {
    serde_json::json!({
        "active": false,
        "session_id": null,
        "active_app": null,
        "metrics": null
    })
}

async fn status_json(worker: &RunningMonitor) -> serde_json::Value {
    let state = worker.state.lock().await;
    serde_json::json!({
        "active": state.active && !worker.task.is_finished(),
        "session_id": worker.session_id,
        "active_app": state.active_app,
        "metrics": state.metrics,
        "error": state.error
    })
}

async fn run_monitor(
    pool: PgPool,
    user_id: i64,
    device_id: String,
    session_id: String,
    mut stop: watch::Receiver<bool>,
    mut domains: mpsc::Receiver<String>,
    state: Arc<Mutex<MonitorState>>,
) -> Result<(), String> {
    let mut system = System::new_all();
    system.refresh_memory();
    system.refresh_cpu_usage();
    let mut networks = Networks::new_with_refreshed_list();
    let mut previous_app: Option<String> = None;
    let mut previous_tick = Instant::now();
    let mut last_flush = Instant::now();
    let mut last_sample: Option<Instant> = None;
    let mut previous_network: Option<(u64, u64)> = None;
    let mut sent_since_sample = 0_u64;
    let mut received_since_sample = 0_u64;
    let mut pending_usage: HashMap<String, f64> = HashMap::new();
    let mut interval = time::interval(POLL_INTERVAL);

    loop {
        tokio::select! {
            _ = interval.tick() => {}
            changed = stop.changed() => {
                if changed.is_err() || *stop.borrow() {
                    break;
                }
                continue;
            }
        }

        let expired = {
            let state = state.lock().await;
            state
                .last_heartbeat
                .is_none_or(|last| last.elapsed() >= HEARTBEAT_TIMEOUT)
        };
        if expired {
            break;
        }

        let now = Instant::now();
        let app_name = foreground_application(&mut system);
        let elapsed = now
            .duration_since(previous_tick)
            .as_secs_f64()
            .min(POLL_INTERVAL.as_secs_f64() * 1.5);
        if let Some(previous) = &previous_app {
            if elapsed > 0.0 {
                *pending_usage.entry(previous.clone()).or_default() += elapsed;
            }
        }
        if let Some(name) = app_name.as_deref() {
            if previous_app.as_deref() != Some(name) {
                record_event(
                    &pool,
                    user_id,
                    &device_id,
                    &session_id,
                    "app_changed",
                    Some(name),
                    None,
                )
                .await?;
            }
        }
        previous_app = app_name.clone();
        previous_tick = now;

        let metrics = sample_metrics(&mut system, &mut networks);
        if let Some((sent, received)) = previous_network {
            sent_since_sample =
                sent_since_sample.saturating_add(metrics.network_sent_total.saturating_sub(sent));
            received_since_sample = received_since_sample
                .saturating_add(metrics.network_received_total.saturating_sub(received));
        }
        previous_network = Some((metrics.network_sent_total, metrics.network_received_total));

        while let Ok(domain) = domains.try_recv() {
            record_event(
                &pool,
                user_id,
                &device_id,
                &session_id,
                "website_visit",
                None,
                Some(&domain),
            )
            .await?;
        }

        if last_flush.elapsed() >= APP_FLUSH_INTERVAL {
            flush_usage(&pool, user_id, &device_id, &pending_usage).await?;
            pending_usage.clear();
            last_flush = now;
        }
        if last_sample.is_none_or(|last| last.elapsed() >= SAMPLE_INTERVAL) {
            insert_sample(
                &pool,
                user_id,
                &device_id,
                &metrics,
                sent_since_sample,
                received_since_sample,
            )
            .await?;
            sent_since_sample = 0;
            received_since_sample = 0;
            last_sample = Some(now);
        }

        let mut shared = state.lock().await;
        shared.active_app = app_name;
        shared.metrics = Some(metrics);
    }

    if let Some(previous) = previous_app {
        let elapsed = Instant::now()
            .duration_since(previous_tick)
            .as_secs_f64()
            .min(POLL_INTERVAL.as_secs_f64() * 1.5);
        if elapsed > 0.0 {
            *pending_usage.entry(previous).or_default() += elapsed;
        }
    }
    flush_usage(&pool, user_id, &device_id, &pending_usage).await?;
    Ok(())
}

async fn flush_usage(
    pool: &PgPool,
    user_id: i64,
    device_id: &str,
    usage: &HashMap<String, f64>,
) -> Result<(), String> {
    for (app_name, duration) in usage {
        if *duration <= 0.0 || app_name.is_empty() {
            continue;
        }
        sqlx::query("INSERT INTO tracker_app_usage (user_id,device_id,usage_day,app_name,duration_seconds) VALUES ($1,$2,$3,$4,$5) ON CONFLICT (user_id,device_id,usage_day,app_name) DO UPDATE SET duration_seconds=tracker_app_usage.duration_seconds+EXCLUDED.duration_seconds,updated_at=NOW()")
            .bind(user_id)
            .bind(device_id)
            .bind(Local::now().date_naive())
            .bind(app_name)
            .bind(duration)
            .execute(pool)
            .await
            .map_err(database_error)?;
    }
    Ok(())
}

async fn record_event(
    pool: &PgPool,
    user_id: i64,
    device_id: &str,
    session_id: &str,
    event_type: &str,
    app_name: Option<&str>,
    domain: Option<&str>,
) -> Result<(), String> {
    sqlx::query("INSERT INTO tracker_activity_events (user_id,device_id,session_id,event_day,event_type,app_name,domain) VALUES ($1,$2,$3,$4,$5,$6,$7)")
        .bind(user_id)
        .bind(device_id)
        .bind(session_id)
        .bind(Local::now().date_naive())
        .bind(event_type)
        .bind(app_name)
        .bind(domain)
        .execute(pool)
        .await
        .map_err(database_error)?;
    Ok(())
}

async fn insert_sample(
    pool: &PgPool,
    user_id: i64,
    device_id: &str,
    metrics: &SystemMetrics,
    sent_bytes: u64,
    received_bytes: u64,
) -> Result<(), String> {
    sqlx::query("INSERT INTO tracker_system_samples (user_id,device_id,sampled_at,sampled_on,cpu_percent,memory_percent,memory_used_bytes,memory_total_bytes,battery_percent,battery_plugged,disk_used_bytes,disk_total_bytes,network_sent_bytes,network_received_bytes) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14)")
        .bind(user_id)
        .bind(device_id)
        .bind(Utc::now())
        .bind(Local::now().date_naive())
        .bind(metrics.cpu_percent)
        .bind(metrics.memory_percent)
        .bind(metrics.memory_used_bytes as i64)
        .bind(metrics.memory_total_bytes as i64)
        .bind(metrics.battery_percent)
        .bind(metrics.battery_plugged)
        .bind(metrics.disk_used_bytes as i64)
        .bind(metrics.disk_total_bytes as i64)
        .bind(sent_bytes.min(i64::MAX as u64) as i64)
        .bind(received_bytes.min(i64::MAX as u64) as i64)
        .execute(pool)
        .await
        .map_err(database_error)?;
    Ok(())
}

fn database_error(error: sqlx::Error) -> String {
    eprintln!("Tracking database operation failed: {error}");
    "Could not save tracking data".to_owned()
}

fn foreground_application(system: &mut System) -> Option<String> {
    unsafe {
        let mut last_input = LASTINPUTINFO {
            cbSize: std::mem::size_of::<LASTINPUTINFO>() as u32,
            dwTime: 0,
        };
        if GetLastInputInfo(&mut last_input) == 0
            || GetTickCount().wrapping_sub(last_input.dwTime) >= IDLE_TIMEOUT
        {
            return None;
        }
        let window = GetForegroundWindow();
        if window.is_null() {
            return None;
        }
        let mut process_id = 0_u32;
        if GetWindowThreadProcessId(window, &mut process_id) == 0 {
            return None;
        }
        if process_id == std::process::id() {
            return Some("Laptop Usage Tracker".to_owned());
        }
        let pid = Pid::from_u32(process_id);
        system.refresh_processes(ProcessesToUpdate::Some(&[pid]), true);
        system
            .process(pid)
            .map(|process| process.name().to_string_lossy().into_owned())
    }
}

fn sample_metrics(system: &mut System, networks: &mut Networks) -> SystemMetrics {
    system.refresh_cpu_usage();
    system.refresh_memory();
    networks.refresh(true);
    let network_sent_total = networks
        .values()
        .map(|network| network.total_transmitted())
        .sum();
    let network_received_total = networks
        .values()
        .map(|network| network.total_received())
        .sum();
    let (disk_used_bytes, disk_total_bytes) = disk_usage();
    let (battery_percent, battery_plugged) = battery_status();
    let total_memory = system.total_memory();
    let used_memory = system.used_memory();
    SystemMetrics {
        cpu_percent: system.global_cpu_usage(),
        memory_percent: if total_memory == 0 {
            0.0
        } else {
            (used_memory as f64 * 100.0 / total_memory as f64) as f32
        },
        memory_used_bytes: used_memory,
        memory_total_bytes: total_memory,
        battery_percent,
        battery_plugged,
        disk_used_bytes,
        disk_total_bytes,
        network_sent_total,
        network_received_total,
    }
}

fn disk_usage() -> (u64, u64) {
    let drive = env::var("SystemDrive").unwrap_or_else(|_| "C:".to_owned());
    let path = format!("{drive}\\");
    let path_wide = path
        .encode_utf16()
        .chain(std::iter::once(0))
        .collect::<Vec<_>>();
    let mut available = 0_u64;
    let mut total = 0_u64;
    let mut free = 0_u64;
    let ok =
        unsafe { GetDiskFreeSpaceExW(path_wide.as_ptr(), &mut available, &mut total, &mut free) };
    if ok == 0 {
        (0, 0)
    } else {
        (total.saturating_sub(free), total)
    }
}

fn battery_status() -> (Option<f32>, Option<bool>) {
    let mut status: SYSTEM_POWER_STATUS = unsafe { std::mem::zeroed() };
    let ok = unsafe { GetSystemPowerStatus(&mut status) };
    if ok == 0 || status.BatteryLifePercent == 255 {
        (None, None)
    } else {
        (
            Some(status.BatteryLifePercent as f32),
            Some(status.ACLineStatus == 1),
        )
    }
}
