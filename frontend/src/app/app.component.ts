import { CommonModule } from '@angular/common';
import { HttpErrorResponse } from '@angular/common/http';
import { Component, OnDestroy, OnInit, inject } from '@angular/core';
import { FormsModule } from '@angular/forms';
import {
  ApiService,
  DashboardData,
  TrackerEvent,
  TrackerSession,
  TrackerTask,
  TrackerUser,
} from './api.service';

type PageId = 'dashboard' | 'apps' | 'websites' | 'sessions' | 'events' | 'tasks' | 'users' | 'settings';

@Component({
  selector: 'tracker-root',
  standalone: true,
  imports: [CommonModule, FormsModule],
  templateUrl: './app.component.html',
  styleUrl: './app.component.css',
})
export class AppComponent implements OnInit, OnDestroy {
  private readonly api = inject(ApiService);
  private refreshHandle: number | null = null;
  private pageHideHandler: (() => void) | null = null;

  user: TrackerUser | null = null;
  page: PageId = 'dashboard';
  loading = true;
  authMode: 'login' | 'register' = 'login';
  displayName = '';
  email = '';
  password = '';
  taskTitle = '';
  taskDescription = '';
  errorMessage = '';
  notice = '';
  busy = false;
  trackingActive = false;
  activeApp: string | null = null;
  dashboard: DashboardData | null = null;
  apps: Array<{ name: string; duration_seconds: number }> = [];
  websites: Array<{ domain: string; visits: number; last_seen: string }> = [];
  sessions: TrackerSession[] = [];
  events: TrackerEvent[] = [];
  tasks: TrackerTask[] = [];
  users: TrackerUser[] = [];
  theme: 'dark' | 'light' = 'dark';
  accent = '#438bff';
  dailyGoalHours = 8;

  readonly pages: Array<{ id: PageId; label: string; icon: string }> = [
    { id: 'dashboard', label: 'Dashboard', icon: 'OV' },
    { id: 'apps', label: 'Apps', icon: 'AP' },
    { id: 'websites', label: 'Websites', icon: 'WE' },
    { id: 'sessions', label: 'Sessions', icon: 'SE' },
    { id: 'events', label: 'Raw Events', icon: 'EV' },
    { id: 'tasks', label: 'To-do list', icon: 'TD' },
    { id: 'settings', label: 'Settings', icon: 'ST' },
  ];

  ngOnInit(): void {
    this.loadPreferences();
    this.api.me().subscribe({
      next: ({ user }) => this.enterApp(user),
      error: (error: unknown) => {
        this.loading = false;
        if (!(error instanceof HttpErrorResponse) || error.status !== 401) {
          this.setError(error);
        }
      },
    });
  }

  ngOnDestroy(): void {
    if (this.refreshHandle !== null) {
      window.clearInterval(this.refreshHandle);
    }
    if (this.pageHideHandler) {
      window.removeEventListener('pagehide', this.pageHideHandler);
    }
  }

  get pageTitle(): string {
    return this.pages.find((item) => item.id === this.page)?.label ?? 'Dashboard';
  }

  get pageDescription(): string {
    const descriptions: Record<PageId, string> = {
      dashboard: 'A clear overview of your activity today.',
      apps: 'Time spent in foreground applications.',
      websites: 'Website domains from the optional browser extension.',
      sessions: 'Tracking sessions and account ownership.',
      events: 'A timeline of app switches and domain visits.',
      tasks: 'Your private to-do list.',
      users: 'Manage account access and roles.',
      settings: 'Privacy, appearance, and tracking controls.',
    };
    return descriptions[this.page];
  }

  get firstName(): string {
    return this.user?.display_name.trim().split(/\s+/)[0] ?? 'there';
  }

  get dailyGoalPercent(): number {
    const goalSeconds = this.dailyGoalHours * 3600;
    const usedSeconds = this.dashboard?.total_app_seconds ?? 0;
    return Math.min(100, Math.round((usedSeconds / goalSeconds) * 100));
  }

  get dailyGoalRemaining(): string {
    const remainingSeconds = Math.max(
      0,
      (this.dailyGoalHours * 3600) - (this.dashboard?.total_app_seconds ?? 0),
    );
    return remainingSeconds === 0 ? 'Goal reached' : `${this.formatDuration(remainingSeconds)} remaining`;
  }

  get weeklyMaxSeconds(): number {
    const values = this.dashboard?.weekly_app_usage?.map((item) => item.duration_seconds) ?? [];
    return Math.max(1, ...values);
  }

  get visiblePages(): Array<{ id: PageId; label: string; icon: string }> {
    return this.user?.role === 'admin'
      ? [...this.pages.slice(0, 6), { id: 'users', label: 'Users & roles', icon: 'UR' }, this.pages[6]]
      : this.pages;
  }

  enterApp(user: TrackerUser): void {
    this.user = user;
    this.page = 'dashboard';
    this.loading = false;
    this.errorMessage = '';
    this.api.startTracking().subscribe({
      next: (state) => {
        this.trackingActive = state.active;
        this.activeApp = null;
        if (state.error) {
          this.errorMessage = state.error;
        }
        this.refreshAll();
        this.startRefreshTimer();
        this.installPageHideHandler();
      },
      error: (error: unknown) => {
        this.setError(error);
        this.refreshAll();
        this.startRefreshTimer();
        this.installPageHideHandler();
      },
    });
  }

  submitAuth(): void {
    this.errorMessage = '';
    this.notice = '';
    this.busy = true;
    const request = this.authMode === 'login'
      ? this.api.login(this.email, this.password)
      : this.api.register(this.displayName, this.email, this.password);
    request.subscribe({
      next: (result) => {
        this.busy = false;
        this.enterApp(result.user);
        if ('message' in result && typeof result.message === 'string') {
          this.notice = result.message;
        }
      },
      error: (error: unknown) => {
        this.busy = false;
        this.setError(error);
      },
    });
  }

  toggleAuthMode(): void {
    this.authMode = this.authMode === 'login' ? 'register' : 'login';
    this.errorMessage = '';
    this.password = '';
  }

  logout(): void {
    this.busy = true;
    this.api.logout().subscribe({
      next: () => this.finishLogout(),
      error: (error: unknown) => {
        this.busy = false;
        this.setError(error);
      },
    });
  }

  finishLogout(): void {
    if (this.refreshHandle !== null) {
      window.clearInterval(this.refreshHandle);
      this.refreshHandle = null;
    }
    if (this.pageHideHandler) {
      window.removeEventListener('pagehide', this.pageHideHandler);
      this.pageHideHandler = null;
    }
    this.user = null;
    this.loading = false;
    this.busy = false;
    this.trackingActive = false;
    this.password = '';
    this.notice = '';
    this.errorMessage = '';
  }

  navigate(page: PageId): void {
    if (page === 'users' && this.user?.role !== 'admin') {
      return;
    }
    this.page = page;
    this.errorMessage = '';
    if (page === 'users') {
      this.loadUsers();
    }
  }

  refreshAll(): void {
    this.api.dashboard().subscribe({
      next: (data) => this.dashboard = data,
      error: (error: unknown) => this.setError(error),
    });
    this.api.apps().subscribe({
      next: ({ apps }) => this.apps = apps,
      error: (error: unknown) => this.setError(error),
    });
    this.api.websites().subscribe({
      next: ({ websites }) => this.websites = websites,
      error: (error: unknown) => this.setError(error),
    });
    this.api.sessions().subscribe({
      next: ({ sessions }) => this.sessions = sessions,
      error: (error: unknown) => this.setError(error),
    });
    this.api.events().subscribe({
      next: ({ events }) => this.events = events,
      error: (error: unknown) => this.setError(error),
    });
    this.api.tasks().subscribe({
      next: ({ tasks }) => this.tasks = tasks,
      error: (error: unknown) => this.setError(error),
    });
    this.api.trackingHeartbeat().subscribe({
      next: (state) => {
        this.trackingActive = state.active;
        this.activeApp = state.active_app;
        if (state.error) {
          this.errorMessage = state.error;
        }
      },
      error: (error: unknown) => this.setError(error),
    });
  }

  startRefreshTimer(): void {
    if (this.refreshHandle !== null) {
      window.clearInterval(this.refreshHandle);
    }
    this.refreshHandle = window.setInterval(() => this.refreshAll(), 10_000);
  }

  toggleTracking(): void {
    const request = this.trackingActive ? this.api.stopTracking() : this.api.startTracking();
    request.subscribe({
      next: (state) => {
        this.trackingActive = state.active;
        this.notice = state.active ? 'Tracking is active on this computer.' : 'Tracking stopped.';
        this.errorMessage = '';
        this.refreshAll();
      },
      error: (error: unknown) => this.setError(error),
    });
  }

  addTask(): void {
    if (!this.taskTitle.trim()) {
      this.errorMessage = 'Enter a task title first.';
      return;
    }
    this.api.createTask(this.taskTitle, this.taskDescription).subscribe({
      next: () => {
        this.taskTitle = '';
        this.taskDescription = '';
        this.notice = 'Task added.';
        this.refreshAll();
      },
      error: (error: unknown) => this.setError(error),
    });
  }

  changeTaskStatus(task: TrackerTask, event: Event): void {
    const status = (event.target as HTMLSelectElement).value as TrackerTask['status'];
    this.api.updateTask(task.id, status).subscribe({
      next: () => this.refreshAll(),
      error: (error: unknown) => this.setError(error),
    });
  }

  deleteTask(task: TrackerTask): void {
    this.api.deleteTask(task.id).subscribe({
      next: () => {
        this.notice = 'Task deleted.';
        this.refreshAll();
      },
      error: (error: unknown) => this.setError(error),
    });
  }

  loadUsers(): void {
    this.api.users().subscribe({
      next: ({ users }) => this.users = users,
      error: (error: unknown) => this.setError(error),
    });
  }

  changeRole(user: TrackerUser, event: Event): void {
    const role = (event.target as HTMLSelectElement).value as TrackerUser['role'];
    this.api.changeRole(user.id, role).subscribe({
      next: ({ user: updated }) => {
        this.users = this.users.map((item) => item.id === updated.id ? updated : item);
        if (this.user?.id === updated.id) {
          this.user = updated;
          if (updated.role !== 'admin') {
            this.navigate('dashboard');
          }
        }
        this.notice = `${updated.display_name}'s role updated.`;
      },
      error: (error: unknown) => {
        this.setError(error);
        this.loadUsers();
      },
    });
  }

  formatDuration(value: number | null | undefined): string {
    const total = Math.max(0, Math.floor(value ?? 0));
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    return hours ? `${hours}h ${minutes}m` : `${minutes}m`;
  }

  formatBytes(value: number | null | undefined): string {
    let amount = Math.max(0, value ?? 0);
    const units = ['B', 'KB', 'MB', 'GB', 'TB'];
    let index = 0;
    while (amount >= 1024 && index < units.length - 1) {
      amount /= 1024;
      index += 1;
    }
    return `${amount.toFixed(1)} ${units[index]}`;
  }

  updateTheme(theme: 'dark' | 'light'): void {
    this.theme = theme;
    this.savePreferences();
  }

  updateAccent(accent: string): void {
    this.accent = accent;
    this.savePreferences();
  }

  updateDailyGoalHours(event: Event): void {
    const value = Number((event.target as HTMLInputElement).value);
    if (Number.isFinite(value)) {
      this.dailyGoalHours = Math.min(12, Math.max(1, Math.round(value)));
      this.savePreferences();
    }
  }

  setError(error: unknown): void {
    if (error instanceof HttpErrorResponse) {
      const detail = error.error?.detail;
      this.errorMessage = typeof detail === 'string'
        ? detail
        : error.status === 0
          ? 'Could not reach the API. Check that the Python service is running.'
          : `Request failed (${error.status}).`;
      if (error.status === 401 && this.user) {
        this.user = null;
        this.trackingActive = false;
      }
      return;
    }
    this.errorMessage = 'An unexpected error occurred.';
  }

  private installPageHideHandler(): void {
    if (this.pageHideHandler) {
      window.removeEventListener('pagehide', this.pageHideHandler);
    }
    this.pageHideHandler = () => {
      const navigation = performance.getEntriesByType('navigation')[0] as
        | PerformanceNavigationTiming
        | undefined;
      if (navigation?.type === 'reload') {
        return;
      }
      if (this.user && this.trackingActive) {
        navigator.sendBeacon('/api/tracking/stop', new Blob([], { type: 'application/json' }));
      }
    };
    window.addEventListener('pagehide', this.pageHideHandler);
  }

  private loadPreferences(): void {
    try {
      const saved = localStorage.getItem('tracker-appearance');
      if (saved) {
        const preferences = JSON.parse(saved) as {
          theme?: string;
          accent?: string;
          dailyGoalHours?: number;
        };
        if (preferences.theme === 'light' || preferences.theme === 'dark') {
          this.theme = preferences.theme;
        }
        if (preferences.accent && /^#[0-9a-f]{6}$/i.test(preferences.accent)) {
          this.accent = preferences.accent;
        }
        if (
          typeof preferences.dailyGoalHours === 'number'
          && Number.isFinite(preferences.dailyGoalHours)
        ) {
          this.dailyGoalHours = Math.min(12, Math.max(1, Math.round(preferences.dailyGoalHours)));
        }
      }
    } catch (error: unknown) {
      this.theme = 'dark';
      this.accent = '#438bff';
      this.notice = 'Saved appearance preferences could not be loaded; defaults were applied.';
      if (!(error instanceof SyntaxError) && !(error instanceof DOMException)) {
        throw error;
      }
    }
    this.applyAppearance();
  }

  private savePreferences(): void {
    try {
      localStorage.setItem(
        'tracker-appearance',
        JSON.stringify({
          theme: this.theme,
          accent: this.accent,
          dailyGoalHours: this.dailyGoalHours,
        }),
      );
    } catch (_error: unknown) {
      this.notice = 'Appearance could not be saved in this browser.';
    }
    this.applyAppearance();
  }

  private applyAppearance(): void {
    const root = document.documentElement;
    root.dataset['theme'] = this.theme;
    root.style.setProperty('--accent', this.accent);
    root.style.setProperty('--accent-ink', this.readableTextColor(this.accent));
  }

  private readableTextColor(hex: string): string {
    const red = parseInt(hex.slice(1, 3), 16);
    const green = parseInt(hex.slice(3, 5), 16);
    const blue = parseInt(hex.slice(5, 7), 16);
    const luminance = (0.2126 * red + 0.7152 * green + 0.0722 * blue) / 255;
    return luminance > 0.58 ? '#111827' : '#ffffff';
  }
}
