import { HttpClient } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';
import { Observable } from 'rxjs';

export interface TrackerUser {
  id: number;
  email: string;
  display_name: string;
  role: 'admin' | 'user';
  created_at?: string;
}

export interface TrackerTask {
  id: number;
  title: string;
  description: string;
  status: 'todo' | 'in_progress' | 'done';
  created_at: string;
}

export interface TrackerSession {
  session_id: string;
  started_at: string;
  ended_at: string | null;
  status: string;
  duration_seconds: number;
  email?: string;
  display_name?: string;
}

export interface TrackerEvent {
  occurred_at: string;
  event_type: string;
  subject: string;
}

export interface DashboardData {
  total_app_seconds: number;
  website_visits: number;
  open_tasks: number;
  latest_sample: {
    cpu_percent: number;
    memory_percent: number;
    memory_used_bytes: number;
    memory_total_bytes: number;
    battery_percent: number | null;
    battery_plugged: boolean | null;
    disk_used_bytes: number;
    disk_total_bytes: number;
  } | null;
  network_sent_bytes: number;
  network_received_bytes: number;
  top_apps: Array<{ name: string; duration_seconds: number }>;
  weekly_app_usage: Array<{ day: string; duration_seconds: number }>;
}

@Injectable({ providedIn: 'root' })
export class ApiService {
  private readonly http = inject(HttpClient);

  me(): Observable<{ user: TrackerUser }> {
    return this.http.get<{ user: TrackerUser }>('/api/auth/me');
  }

  login(email: string, password: string): Observable<{ user: TrackerUser }> {
    return this.http.post<{ user: TrackerUser }>('/api/auth/login', { email, password });
  }

  register(
    displayName: string,
    email: string,
    password: string,
  ): Observable<{ user: TrackerUser; message: string }> {
    return this.http.post<{ user: TrackerUser; message: string }>('/api/auth/register', {
      display_name: displayName,
      email,
      password,
    });
  }

  logout(): Observable<void> {
    return this.http.post<void>('/api/auth/logout', {});
  }

  dashboard(): Observable<DashboardData> {
    return this.http.get<DashboardData>('/api/dashboard');
  }

  apps(): Observable<{ apps: Array<{ name: string; duration_seconds: number }> }> {
    return this.http.get<{ apps: Array<{ name: string; duration_seconds: number }> }>('/api/apps');
  }

  websites(): Observable<{ websites: Array<{ domain: string; visits: number; last_seen: string }> }> {
    return this.http.get<{ websites: Array<{ domain: string; visits: number; last_seen: string }> }>('/api/websites');
  }

  sessions(): Observable<{ sessions: TrackerSession[] }> {
    return this.http.get<{ sessions: TrackerSession[] }>('/api/sessions');
  }

  events(): Observable<{ events: TrackerEvent[] }> {
    return this.http.get<{ events: TrackerEvent[] }>('/api/events');
  }

  tasks(): Observable<{ tasks: TrackerTask[] }> {
    return this.http.get<{ tasks: TrackerTask[] }>('/api/tasks');
  }

  createTask(title: string, description: string): Observable<{ task: TrackerTask }> {
    return this.http.post<{ task: TrackerTask }>('/api/tasks', { title, description });
  }

  updateTask(taskId: number, status: TrackerTask['status']): Observable<{ updated: boolean }> {
    return this.http.patch<{ updated: boolean }>(`/api/tasks/${taskId}`, { status });
  }

  deleteTask(taskId: number): Observable<void> {
    return this.http.delete<void>(`/api/tasks/${taskId}`);
  }

  startTracking(): Observable<{
    active: boolean;
    session_id: string | null;
    error?: string | null;
  }> {
    return this.http.post<{
      active: boolean;
      session_id: string | null;
      error?: string | null;
    }>('/api/tracking/start', {});
  }

  stopTracking(): Observable<{ active: boolean }> {
    return this.http.post<{ active: boolean }>('/api/tracking/stop', {});
  }

  users(): Observable<{ users: TrackerUser[] }> {
    return this.http.get<{ users: TrackerUser[] }>('/api/admin/users');
  }

  changeRole(userId: number, role: TrackerUser['role']): Observable<{ user: TrackerUser }> {
    return this.http.patch<{ user: TrackerUser }>(`/api/admin/users/${userId}/role`, { role });
  }

  trackingHeartbeat(): Observable<{
    active: boolean;
    session_id: string | null;
    active_app: string | null;
    error?: string | null;
  }> {
    return this.http.post<{
      active: boolean;
      session_id: string | null;
      active_app: string | null;
      error?: string | null;
    }>('/api/tracking/heartbeat', {});
  }
}
