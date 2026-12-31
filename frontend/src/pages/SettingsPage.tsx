import { useCallback, useEffect, useState } from 'react';
import { useAuthStore } from '@/stores/authStore';
import {
  Settings,
  Key,
  Shield,
  HardDrive,
  Database,
  CheckCircle2,
  XCircle,
  Loader2,
  Eye,
  EyeOff,
  ExternalLink,
  Image,
  Gamepad2,
  MessageSquare,
  Share2,
  Download,
  Copy,
  Check,
  Monitor,
  Activity,
  RefreshCw,
  RotateCcw,
} from 'lucide-react';
import {
  getSettings,
  changePassword,
  saveApiKey,
  deleteApiKey,
  savePreferences,
  migrateThumbnailCache,
  getPreviewBackfill,
  startPreviewBackfill,
  getPerformanceDiagnostics,
  resetPerformanceDiagnostics,
} from '@/api/settings';
import type {
  AppSettings,
  PerformanceMetric,
  PerformanceSnapshot,
  PreviewBackfillJob,
  ToneMapAlgorithm,
} from '@/api/settings';
import { Save, Trash2, Sparkles } from 'lucide-react';
import { createDeviceToken, listDevices, revokeDevice, SYNC_APP_DOWNLOADS } from '@/api/devices';
import type { SyncDevice } from '@/api/devices';
import { timeAgo } from '@/lib/formatters';
import { HdrRedo } from '@/components/settings/HdrRedo';
import { LoadingSpinner } from '@/components/shared/LoadingSpinner';

export function SettingsPage() {
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [loading, setLoading] = useState(true);
  const [devicesVersion, setDevicesVersion] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [migratingThumbnails, setMigratingThumbnails] = useState(false);
  const [thumbnailMigrationResult, setThumbnailMigrationResult] = useState<string | null>(null);
  const [previewJob, setPreviewJob] = useState<PreviewBackfillJob | null>(null);
  const [startingPreviews, setStartingPreviews] = useState(false);

  // Password change state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showCurrent, setShowCurrent] = useState(false);
  const [showNew, setShowNew] = useState(false);
  const [pwChanging, setPwChanging] = useState(false);
  const [pwResult, setPwResult] = useState<{ ok: boolean; message: string } | null>(null);

  useEffect(() => {
    loadSettings();
    getPreviewBackfill().then(setPreviewJob).catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!previewJob || !['pending', 'running'].includes(previewJob.status)) return;
    const timer = window.setInterval(() => {
      getPreviewBackfill().then(setPreviewJob).catch(() => undefined);
    }, 1200);
    return () => window.clearInterval(timer);
  }, [previewJob]);

  const loadSettings = async () => {
    try {
      const data = await getSettings();
      setSettings(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to load settings');
    } finally {
      setLoading(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (newPassword !== confirmPassword) {
      setPwResult({ ok: false, message: 'New passwords do not match' });
      return;
    }
    if (newPassword.length < 6) {
      setPwResult({ ok: false, message: 'Password must be at least 6 characters' });
      return;
    }

    try {
      setPwChanging(true);
      setPwResult(null);
      const { token } = await changePassword(currentPassword, newPassword);
      useAuthStore.getState().setToken(token);
      // A password change signs out every sync PC; show the emptied list.
      setDevicesVersion((v) => v + 1);
      setPwResult({ ok: true, message: 'Password changed successfully' });
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
    } catch (err) {
      const message = err instanceof Error ? err.message : 'Failed to change password';
      setPwResult({ ok: false, message });
    } finally {
      setPwChanging(false);
    }
  };

  const handleMigrateThumbnails = async () => {
    try {
      setMigratingThumbnails(true);
      setThumbnailMigrationResult(null);
      const result = await migrateThumbnailCache();
      setThumbnailMigrationResult(
        result.moved > 0
          ? `Moved ${result.moved.toLocaleString()} thumbnails`
          : 'Thumbnail cache is up to date',
      );
      await loadSettings();
    } catch (err) {
      setThumbnailMigrationResult(
        err instanceof Error ? err.message : 'Thumbnail migration failed',
      );
    } finally {
      setMigratingThumbnails(false);
    }
  };

  const handleBuildPreviews = async () => {
    try {
      setStartingPreviews(true);
      setError(null);
      setPreviewJob(await startPreviewBackfill());
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start preview generation');
    } finally {
      setStartingPreviews(false);
    }
  };

  if (loading) {
    return (
      <div className="flex items-center justify-center py-24">
        <LoadingSpinner size="lg" />
      </div>
    );
  }

  if (error || !settings) {
    return (
      <div className="text-center py-12">
        <p className="text-accent-danger">{error || 'Failed to load settings'}</p>
      </div>
    );
  }

  return (
    <div>
      <div className="flex items-center gap-3 mb-6">
        <Settings className="h-6 w-6 text-text-muted" />
        <h1 className="display-title text-3xl sm:text-4xl text-text-primary">Settings</h1>
      </div>

      <div className="space-y-6 max-w-2xl">
        {/* Library Stats */}
        <section className="bg-bg-secondary border border-border rounded-lg p-6">
          <div className="flex items-center gap-2 mb-4">
            <Database className="h-5 w-5 text-accent-primary" />
            <h2 className="text-lg font-medium text-text-primary">Library Stats</h2>
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 gap-4">
            <StatCard icon={<Gamepad2 className="h-4 w-4" />} label="Games" value={settings.game_count} />
            <StatCard icon={<Image className="h-4 w-4" />} label="Screenshots" value={settings.screenshot_count} />
            <StatCard icon={<MessageSquare className="h-4 w-4" />} label="Annotations" value={settings.annotation_count} />
            <StatCard icon={<Share2 className="h-4 w-4" />} label="Active Shares" value={settings.active_share_count} />
            <StatCard icon={<Download className="h-4 w-4" />} label="Imports" value={settings.import_session_count} />
            <StatCard icon={<HardDrive className="h-4 w-4" />} label="Disk Usage" value={settings.library_size} />
            <StatCard icon={<HardDrive className="h-4 w-4" />} label="Thumbnail Cache" value={settings.thumbnail_cache_size} />
          </div>

          <div className="flex items-center gap-3 mt-4">
            <button
              type="button"
              onClick={handleMigrateThumbnails}
              disabled={migratingThumbnails}
              className="flex items-center gap-2 px-3 py-1.5 bg-bg-tertiary text-text-primary rounded-md text-sm hover:bg-bg-tertiary/80 transition-colors disabled:opacity-50"
            >
              {migratingThumbnails ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <HardDrive className="h-4 w-4" />
              )}
              Migrate thumbnails
            </button>
            {thumbnailMigrationResult && (
              <span className="text-xs text-text-muted">{thumbnailMigrationResult}</span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-3 mt-3">
            <button
              type="button"
              onClick={handleBuildPreviews}
              disabled={startingPreviews || previewJob?.status === 'pending' || previewJob?.status === 'running'}
              className="flex items-center gap-2 px-3 py-1.5 bg-bg-tertiary text-text-primary rounded-md text-sm hover:bg-bg-tertiary/80 transition-colors disabled:opacity-50"
            >
              {(startingPreviews || previewJob?.status === 'pending' || previewJob?.status === 'running') ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Monitor className="h-4 w-4" />
              )}
              Repair image cache
            </button>
            {previewJob && (
              <span className="text-xs text-text-muted">
                {previewJob.status === 'completed'
                  ? `${previewJob.processed.toLocaleString()} images checked`
                  : `${previewJob.processed.toLocaleString()} / ${previewJob.total.toLocaleString()}`}
                {previewJob.errors > 0 ? ` · ${previewJob.errors.toLocaleString()} errors` : ''}
              </span>
            )}
          </div>
        </section>

        <PerformanceSection />

        {/* Configuration */}
        <section className="bg-bg-secondary border border-border rounded-lg p-6">
          <div className="flex items-center gap-2 mb-4">
            <Settings className="h-5 w-5 text-accent-primary" />
            <h2 className="text-lg font-medium text-text-primary">Configuration</h2>
          </div>

          <div className="space-y-3 text-sm">
            <ConfigRow label="Base URL" value={settings.base_url} />
            <ConfigRow label="Library Path" value={settings.library_dir} />
            <ConfigRow label="Thumbnail Cache" value={settings.thumbnail_dir} />
            <ConfigRow label="Max Upload Size" value={`${settings.max_upload_size_mb} MB`} />
            <ConfigRow label="Thumbnail Quality" value={`${settings.thumbnail_quality}%`} />
            <ConfigRow label="Preview Width" value={`${settings.preview_max_width}px`} />
            <ConfigRow label="Import Rate Limit" value={`${settings.import_rate_limit_ms}ms`} />
            <ConfigRow label="Token Expiry" value={`${settings.token_expiry_days} days`} />
            <ConfigRow
              label="Authentication"
              value={settings.auth_disabled ? 'Disabled' : 'Enabled'}
              highlight={settings.auth_disabled ? 'warning' : 'success'}
            />
          </div>

          <p className="mt-4 text-xs text-text-muted">
            Configuration is managed via environment variables (GAMEVAULT_*) in your
            docker-compose.yml or .env file.
          </p>
        </section>

        {/* API Keys */}
        <section className="bg-bg-secondary border border-border rounded-lg p-6">
          <div className="flex items-center gap-2 mb-4">
            <Key className="h-5 w-5 text-accent-primary" />
            <h2 className="text-lg font-medium text-text-primary">API Keys</h2>
          </div>
          <p className="text-sm text-text-secondary mb-4">
            API keys enhance metadata fetching for game covers, descriptions, and details.
            Save them here or set via environment variables.
          </p>

          <div className="space-y-3">
            <ApiKeyRow
              name="Steam Web API"
              keyName="steam_api_key"
              isSet={settings.has_steam_api_key}
              description="Fetches game metadata from the Steam Store API"
              docUrl="https://steamcommunity.com/dev/apikey"
              onSaved={loadSettings}
            />
            <ApiKeyRow
              name="SteamGridDB"
              keyName="steamgriddb_api_key"
              isSet={settings.has_steamgriddb_api_key}
              description="High-quality game cover art from the community"
              docUrl="https://www.steamgriddb.com/profile/preferences/api"
              onSaved={loadSettings}
            />
            <ApiKeyRow
              name="IGDB Client ID"
              keyName="igdb_client_id"
              isSet={settings.has_igdb_credentials}
              description="Twitch/IGDB client ID for non-Steam game metadata"
              docUrl="https://api-docs.igdb.com/#getting-started"
              onSaved={loadSettings}
            />
            <ApiKeyRow
              name="IGDB Client Secret"
              keyName="igdb_client_secret"
              isSet={settings.has_igdb_credentials}
              description="Twitch/IGDB client secret (paired with Client ID)"
              docUrl="https://api-docs.igdb.com/#getting-started"
              onSaved={loadSettings}
            />
          </div>
        </section>

        {/* Special K + HDR */}
        <SpecialKSection settings={settings} onSaved={loadSettings} />

        {/* Sync app */}
        <SyncAppSection key={devicesVersion} authDisabled={settings.auth_disabled} />

        {/* Password Change */}
        {!settings.auth_disabled && (
          <section className="bg-bg-secondary border border-accent-danger/20 rounded-lg p-6">
            <div className="flex items-center gap-2 mb-4">
              <Shield className="h-5 w-5 text-accent-danger" />
              <h2 className="text-lg font-medium text-text-primary">Security</h2>
            </div>

            <form onSubmit={handleChangePassword} className="space-y-4">
              <div>
                <label className="block text-sm text-text-secondary mb-1.5">
                  Current Password
                </label>
                <div className="relative">
                  <input
                    type={showCurrent ? 'text' : 'password'}
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    className="w-full bg-bg-primary border border-border rounded-md px-3 py-2 text-sm text-text-primary focus:outline-none focus:border-accent-primary pr-10"
                    placeholder="Enter current password"
                    required
                  />
                  <button
                    type="button"
                    onClick={() => setShowCurrent(!showCurrent)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-text-muted hover:text-text-primary"
                  >
                    {showCurrent ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm text-text-secondary mb-1.5">
                  New Password
                </label>
                <div className="relative">
                  <input
                    type={showNew ? 'text' : 'password'}
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    className="w-full bg-bg-primary border border-border rounded-md px-3 py-2 text-sm text-text-primary focus:outline-none focus:border-accent-primary pr-10"
                    placeholder="Enter new password (min 6 chars)"
                    required
                    minLength={6}
                  />
                  <button
                    type="button"
                    onClick={() => setShowNew(!showNew)}
                    className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-text-muted hover:text-text-primary"
                  >
                    {showNew ? (
                      <EyeOff className="h-4 w-4" />
                    ) : (
                      <Eye className="h-4 w-4" />
                    )}
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm text-text-secondary mb-1.5">
                  Confirm New Password
                </label>
                <input
                  type="password"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  className="w-full bg-bg-primary border border-border rounded-md px-3 py-2 text-sm text-text-primary focus:outline-none focus:border-accent-primary"
                  placeholder="Re-enter new password"
                  required
                  minLength={6}
                />
              </div>

              {pwResult && (
                <div
                  className={`flex items-center gap-2 px-3 py-2 rounded-md text-sm ${
                    pwResult.ok
                      ? 'bg-accent-success/10 text-accent-success border border-accent-success/20'
                      : 'bg-accent-danger/10 text-accent-danger border border-accent-danger/20'
                  }`}
                >
                  {pwResult.ok ? (
                    <CheckCircle2 className="h-4 w-4 flex-shrink-0" />
                  ) : (
                    <XCircle className="h-4 w-4 flex-shrink-0" />
                  )}
                  {pwResult.message}
                </div>
              )}

              <button
                type="submit"
                disabled={pwChanging || !currentPassword || !newPassword || !confirmPassword}
                className="flex items-center gap-2 px-4 py-2 bg-accent-danger text-white rounded-md text-sm font-medium hover:bg-accent-danger/90 transition-colors disabled:opacity-50"
              >
                {pwChanging && <Loader2 className="h-4 w-4 animate-spin" />}
                Change Password
              </button>
            </form>
          </section>
        )}

        {/* About */}
        <section className="bg-bg-secondary border border-border rounded-lg p-6">
          <h2 className="text-lg font-medium text-text-primary mb-2">About GameVault</h2>
          <p className="text-sm text-text-secondary">
            Self-hosted game screenshot manager. Organize, annotate, and share your
            gaming memories.
          </p>
          <p className="text-xs text-text-muted mt-2">
            Built with FastAPI + React + SQLite
          </p>
        </section>
      </div>
    </div>
  );
}

// ── Sub-components ───────────────────────────────────────────────────

function StatCard({
  icon,
  label,
  value,
}: {
  icon: React.ReactNode;
  label: string;
  value: number | string;
}) {
  return (
    <div className="bg-bg-primary border border-border rounded-lg p-3">
      <div className="flex items-center gap-2 text-text-muted mb-1">
        {icon}
        <span className="text-xs">{label}</span>
      </div>
      <p className="text-lg font-semibold text-text-primary">
        {typeof value === 'number' ? value.toLocaleString() : value}
      </p>
    </div>
  );
}

const PERFORMANCE_LABELS: Record<string, string> = {
  gallery_cursor: 'Gallery loading',
  gallery_offset: 'Legacy gallery loading',
  game_list_private: 'Library game list',
  game_list_public: 'Public game list',
  thumbnail_bundle: 'Thumbnail creation',
  preview: 'Preview creation',
  steam_file: 'Steam import file',
  specialk_file: 'Special K import file',
  browser_file: 'Browser upload file',
  'private.thumbnail': 'Private thumbnails',
  'private.preview': 'Private previews',
  'private.full': 'Private full-size renders',
  'private.original': 'Private originals',
  'private.cover': 'Private covers',
  'public.thumbnail': 'Public thumbnails',
  'public.preview': 'Public previews',
  'public.full': 'Public full-size renders',
  'public.original': 'Public originals',
  'public.cover': 'Public covers',
};

function formatDuration(milliseconds: number): string {
  if (milliseconds < 1) return '<1 ms';
  if (milliseconds < 1000) return `${Math.round(milliseconds)} ms`;
  return `${(milliseconds / 1000).toFixed(1)} s`;
}

function PerformanceSection() {
  const [snapshot, setSnapshot] = useState<PerformanceSnapshot | null>(null);
  const [refreshing, setRefreshing] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      setRefreshing(true);
      setSnapshot(await getPerformanceDiagnostics());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Performance data unavailable');
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(refresh, 10_000);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const reset = async () => {
    try {
      setRefreshing(true);
      setSnapshot(await resetPerformanceDiagnostics());
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not reset performance data');
    } finally {
      setRefreshing(false);
    }
  };

  const metrics = [...(snapshot?.metrics ?? [])].sort((left, right) => {
    const leftConcern = Number(left.p95_ms >= left.threshold_ms || left.recent_error_count > 0);
    const rightConcern = Number(right.p95_ms >= right.threshold_ms || right.recent_error_count > 0);
    return rightConcern - leftConcern || left.stage.localeCompare(right.stage)
      || left.operation.localeCompare(right.operation);
  });
  const needsAttention = metrics.some(
    (metric) => metric.p95_ms >= metric.threshold_ms || metric.recent_error_count > 0,
  );

  return (
    <section className="bg-bg-secondary border border-border rounded-lg p-6">
      <div className="flex items-center justify-between gap-3 mb-4">
        <div className="flex items-center gap-2 min-w-0">
          <Activity className="h-5 w-5 shrink-0 text-accent-primary" />
          <h2 className="text-lg font-medium text-text-primary">Performance</h2>
          {snapshot && snapshot.total_measurements > 0 && (
            <span className={needsAttention ? 'text-xs text-accent-warning' : 'text-xs text-accent-success'}>
              {needsAttention ? 'Needs attention' : 'Healthy'}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1 shrink-0">
          <button
            type="button"
            onClick={() => void refresh()}
            disabled={refreshing}
            title="Refresh performance data"
            aria-label="Refresh performance data"
            className="p-2 text-text-muted hover:text-text-primary disabled:opacity-50"
          >
            <RefreshCw className={`h-4 w-4 ${refreshing ? 'animate-spin' : ''}`} />
          </button>
          <button
            type="button"
            onClick={() => void reset()}
            disabled={refreshing || !snapshot?.total_measurements}
            title="Reset performance data"
            aria-label="Reset performance data"
            className="p-2 text-text-muted hover:text-text-primary disabled:opacity-50"
          >
            <RotateCcw className="h-4 w-4" />
          </button>
        </div>
      </div>

      {error && <p className="text-sm text-accent-danger">{error}</p>}
      {!error && metrics.length === 0 && (
        <p className="text-sm text-text-muted">Waiting for activity</p>
      )}
      {metrics.length > 0 && (
        <div>
          <div className="grid grid-cols-[minmax(0,1fr)_52px_64px] sm:grid-cols-[minmax(0,1fr)_64px_78px_78px] gap-2 sm:gap-3 pb-2 text-xs text-text-muted border-b border-border">
            <span>Activity</span>
            <span className="text-right">Samples</span>
            <span className="text-right">Typical</span>
            <span className="hidden sm:block text-right">Slowest</span>
          </div>
          {metrics.map((metric: PerformanceMetric) => {
            const concern = metric.p95_ms >= metric.threshold_ms || metric.recent_error_count > 0;
            return (
              <div
                key={`${metric.stage}:${metric.operation}`}
                className="grid grid-cols-[minmax(0,1fr)_52px_64px] sm:grid-cols-[minmax(0,1fr)_64px_78px_78px] gap-2 sm:gap-3 py-2.5 border-b border-border/50 last:border-0 text-sm"
              >
                <div className="min-w-0">
                  <p className="truncate text-text-primary">
                    {PERFORMANCE_LABELS[metric.operation] ?? metric.operation}
                  </p>
                  <p className="text-xs text-text-muted capitalize">{metric.stage}</p>
                </div>
                <span className="self-center text-right tabular-nums text-text-secondary">
                  {metric.count.toLocaleString()}
                </span>
                <span className={`self-center text-right tabular-nums ${concern ? 'text-accent-warning' : 'text-text-secondary'}`}>
                  {formatDuration(metric.p95_ms)}
                </span>
                <span className="hidden sm:block self-center text-right tabular-nums text-text-secondary">
                  {formatDuration(metric.max_ms)}
                </span>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

function ConfigRow({
  label,
  value,
  highlight,
}: {
  label: string;
  value: string;
  highlight?: 'success' | 'warning';
}) {
  const valueColor = highlight === 'success'
    ? 'text-accent-success'
    : highlight === 'warning'
      ? 'text-accent-warning'
      : 'text-text-primary';

  return (
    <div className="flex items-center justify-between py-1.5 border-b border-border/50 last:border-0">
      <span className="text-text-secondary">{label}</span>
      <span className={`font-mono text-xs ${valueColor}`}>{value}</span>
    </div>
  );
}

function SpecialKSection({
  settings,
  onSaved,
}: {
  settings: AppSettings;
  onSaved: () => void;
}) {
  const [path, setPath] = useState(settings.specialk_path);
  const [algorithm, setAlgorithm] = useState<ToneMapAlgorithm>(settings.tone_map_algorithm);
  const [exposure, setExposure] = useState(settings.tone_map_exposure);
  const [saving, setSaving] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);

  const dirty =
    path !== settings.specialk_path
    || algorithm !== settings.tone_map_algorithm
    || Math.abs(exposure - settings.tone_map_exposure) > 0.001;

  const handleSave = async () => {
    try {
      setSaving(true);
      setResult(null);
      await savePreferences({
        specialk_path: path,
        tone_map_algorithm: algorithm,
        tone_map_exposure: exposure,
      });
      setResult({ ok: true, message: 'Saved' });
      onSaved();
    } catch (err) {
      setResult({
        ok: false,
        message: err instanceof Error ? err.message : 'Failed to save',
      });
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="bg-bg-secondary border border-border rounded-lg p-6">
      <div className="flex items-center gap-2 mb-4">
        <Sparkles className="h-5 w-5 text-accent-primary" />
        <h2 className="text-lg font-medium text-text-primary">Special K & HDR</h2>
      </div>
      <p className="text-sm text-text-secondary mb-4">
        Configure the path Special K writes screenshots to, and how HDR captures
        (.jxr / HDR .png) are converted for the gallery. The original file is
        always preserved on disk for download.
      </p>

      <div className="space-y-4">
        <div>
          <label className="block text-sm font-medium text-text-secondary mb-1">
            Screenshots root path
          </label>
          <input
            type="text"
            value={path}
            onChange={(e) => setPath(e.target.value)}
            placeholder="e.g. C:\Users\You\Documents\My Mods\SpecialK\Profiles"
            className="w-full px-3 py-2 bg-bg-primary border border-border rounded-md text-sm text-text-primary placeholder-text-muted focus:outline-none focus:border-accent-primary font-mono"
          />
          <p className="text-xs text-text-muted mt-1">
            Top-level subfolders are treated as games. Used as the default in the
            Special K Import page.
          </p>
        </div>

        <div>
          <label className="block text-sm font-medium text-text-secondary mb-1">
            HDR look
          </label>
          <select
            aria-label="HDR look"
            value={algorithm}
            onChange={(e) => setAlgorithm(e.target.value as ToneMapAlgorithm)}
            className="w-full px-3 py-2 bg-bg-primary border border-border rounded-md text-sm text-text-primary focus:outline-none focus:border-accent-primary"
          >
            <option value="natural">Natural (recommended)</option>
            <option value="aces">ACES filmic (more contrast)</option>
            <option value="reinhard">Reinhard (flat and bright)</option>
            <option value="clip">Hard clip (loses highlights)</option>
          </select>
          <p className="text-xs text-text-muted mt-1">
            With Natural, the viewer shows JXR captures in real HDR on an HDR screen.
            The other looks are SDR on every screen.
          </p>
        </div>

        <div>
          <label className="flex items-center justify-between text-sm font-medium text-text-secondary mb-1">
            <span>HDR exposure</span>
            <span className="font-mono text-text-primary">{exposure.toFixed(2)}</span>
          </label>
          <input
            type="range"
            min={0.1}
            max={4}
            step={0.05}
            value={exposure}
            onChange={(e) => setExposure(parseFloat(e.target.value))}
            className="w-full"
          />
          <p className="text-xs text-text-muted mt-1">
            Lower values darken the SDR result, higher values brighten it. 1.0 is neutral.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <button
            onClick={handleSave}
            disabled={saving || !dirty}
            className="flex items-center gap-2 px-3 py-1.5 bg-accent-primary text-on-accent rounded-md text-sm font-medium hover:bg-accent-primary/90 transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
          >
            {saving ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            Save
          </button>
          {result && (
            <span
              className={`text-xs ${
                result.ok ? 'text-accent-success' : 'text-accent-danger'
              }`}
            >
              {result.message}
            </span>
          )}
        </div>

        <HdrRedo unsaved={dirty} />
      </div>
    </section>
  );
}

async function copyText(text: string): Promise<boolean> {
  try {
    // The clipboard API needs HTTPS or localhost; plain-HTTP home servers use the fallback.
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.style.position = 'fixed';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
    }
    return true;
  } catch {
    window.prompt('Copy this:', text);
    return false;
  }
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={async () => {
        if (await copyText(text)) {
          setCopied(true);
          setTimeout(() => setCopied(false), 2000);
        }
      }}
      className="flex items-center gap-1.5 px-3 py-2 bg-bg-tertiary border border-border text-text-primary rounded-md text-sm hover:bg-border transition-colors flex-shrink-0"
    >
      {copied ? <Check className="h-4 w-4 text-accent-success" /> : <Copy className="h-4 w-4" />}
      {copied ? 'Copied' : label}
    </button>
  );
}

function SyncAppSection({ authDisabled }: { authDisabled: boolean }) {
  const [devices, setDevices] = useState<SyncDevice[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [scriptName, setScriptName] = useState('');
  const [newToken, setNewToken] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const serverAddress = window.location.origin;

  const load = useCallback(async () => {
    try {
      setDevices(await listDevices());
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load signed-in PCs');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleRevoke = async (device: SyncDevice) => {
    if (!window.confirm(`Sign out "${device.name}"? It stops uploading until someone signs it in again.`)) {
      return;
    }
    try {
      await revokeDevice(device.id);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not sign that PC out');
    }
  };

  const handleCreate = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!scriptName.trim()) return;
    setCreating(true);
    try {
      const { token } = await createDeviceToken(scriptName.trim());
      setNewToken(token);
      setScriptName('');
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not create a token');
    } finally {
      setCreating(false);
    }
  };

  return (
    <section className="bg-bg-secondary border border-border rounded-lg p-6">
      <div className="flex items-center gap-2 mb-4">
        <Monitor className="h-5 w-5 text-accent-primary" />
        <h2 className="text-lg font-medium text-text-primary">GameVault Sync</h2>
      </div>
      <p className="text-sm text-text-secondary mb-4">
        The GameVault Sync app backs up new Steam and Special K screenshots from your gaming PC on its
        own. Install it, enter this server&apos;s address
        {authDisabled ? '' : ' and your password'}, and it keeps running in the tray.
      </p>

      <div className="flex flex-wrap items-center gap-3 mb-5">
        <a
          href={SYNC_APP_DOWNLOADS.installer}
          className="flex items-center gap-2 px-4 py-2 bg-accent-primary text-on-accent rounded-md text-sm font-medium hover:bg-accent-primary/90 transition-colors"
        >
          <Download className="h-4 w-4" />
          Download for Windows
        </a>
        <a
          href={SYNC_APP_DOWNLOADS.portable}
          className="text-sm text-text-secondary hover:text-text-primary underline-offset-2 hover:underline"
        >
          Portable .exe
        </a>
        <a
          href={SYNC_APP_DOWNLOADS.readme}
          target="_blank"
          rel="noreferrer"
          className="flex items-center gap-1 text-sm text-text-secondary hover:text-text-primary underline-offset-2 hover:underline"
        >
          Linux, macOS and scripts <ExternalLink className="h-3.5 w-3.5" />
        </a>
      </div>

      <label className="block text-sm text-text-secondary mb-1.5">Server address for the app</label>
      <div className="flex items-center gap-3 mb-6">
        <code className="flex-1 bg-bg-primary border border-border rounded-md px-3 py-2 text-sm font-mono text-text-primary truncate select-all">
          {serverAddress}
        </code>
        <CopyButton text={serverAddress} label="Copy" />
      </div>

      <h3 className="text-sm font-medium text-text-primary mb-2">Signed-in PCs</h3>
      {error && <p className="text-sm text-accent-danger mb-2">{error}</p>}
      {devices === null && !error ? (
        <p className="text-sm text-text-muted">Loading…</p>
      ) : devices && devices.length > 0 ? (
        <ul className="divide-y divide-border border border-border rounded-md mb-3">
          {devices.map((device) => (
            <li key={device.id} className="flex items-center gap-3 px-3 py-2.5">
              <Monitor className="h-4 w-4 text-text-muted flex-shrink-0" />
              <div className="flex-1 min-w-0">
                <p className="text-sm text-text-primary truncate">{device.name}</p>
                <p className="text-xs text-text-muted">
                  {device.last_used_at
                    ? `Last synced ${timeAgo(device.last_used_at)}`
                    : `Signed in ${timeAgo(device.created_at)}, not used yet`}
                </p>
              </div>
              <button
                type="button"
                onClick={() => handleRevoke(device)}
                className="px-3 py-1.5 text-sm text-accent-danger border border-accent-danger/30 rounded-md hover:bg-accent-danger/10 transition-colors"
              >
                Sign out
              </button>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-text-muted mb-3">No PCs signed in yet.</p>
      )}
      <p className="text-xs text-text-muted mb-5">
        A PC stays signed in until you sign it out here{authDisabled ? '' : ' or change your password'}. Its
        sign-in can only upload screenshots; it can&apos;t view or delete anything.
      </p>

      <details className="group">
        <summary className="text-sm text-text-secondary cursor-pointer hover:text-text-primary">
          Create a token for a script or a headless install
        </summary>
        <form onSubmit={handleCreate} className="flex items-center gap-3 mt-3">
          <input
            type="text"
            value={scriptName}
            onChange={(e) => setScriptName(e.target.value)}
            placeholder="Name, e.g. Steam Deck"
            maxLength={80}
            className="flex-1 bg-bg-primary border border-border rounded-md px-3 py-2 text-sm text-text-primary placeholder:text-text-muted focus:outline-none focus:border-accent-primary"
          />
          <button
            type="submit"
            disabled={creating || !scriptName.trim()}
            className="px-3 py-2 bg-bg-tertiary border border-border text-text-primary rounded-md text-sm hover:bg-border transition-colors disabled:opacity-50"
          >
            {creating ? 'Creating…' : 'Create'}
          </button>
        </form>
        {newToken && (
          <div className="mt-3 space-y-2">
            <div className="flex items-center gap-3">
              <code className="flex-1 bg-bg-primary border border-border rounded-md px-3 py-2 text-xs font-mono text-text-primary truncate select-all">
                {newToken}
              </code>
              <CopyButton text={newToken} label="Copy token" />
            </div>
            <p className="text-xs text-accent-warning">
              This is shown once. Use it with{' '}
              <code className="bg-bg-primary px-1 rounded">gamevault-sync --server {serverAddress} --token …</code>
            </p>
          </div>
        )}
      </details>
    </section>
  );
}

function ApiKeyRow({
  name,
  keyName,
  isSet,
  description,
  docUrl,
  onSaved,
}: {
  name: string;
  keyName: string;
  isSet: boolean;
  description: string;
  docUrl: string;
  onSaved: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState('');
  const [saving, setSaving] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);

  const handleSave = async () => {
    if (!value.trim()) return;
    try {
      setSaving(true);
      setResult(null);
      await saveApiKey(keyName, value.trim());
      setResult({ ok: true, message: 'Saved' });
      setValue('');
      setEditing(false);
      onSaved();
    } catch (err) {
      setResult({ ok: false, message: err instanceof Error ? err.message : 'Failed to save' });
    } finally {
      setSaving(false);
    }
  };

  const handleRemove = async () => {
    try {
      setDeleting(true);
      setResult(null);
      await deleteApiKey(keyName);
      setResult({ ok: true, message: 'Removed' });
      onSaved();
    } catch (err) {
      setResult({ ok: false, message: err instanceof Error ? err.message : 'Failed to remove' });
    } finally {
      setDeleting(false);
    }
  };

  return (
    <div className="p-3 bg-bg-primary border border-border rounded-lg">
      <div className="flex items-start gap-3">
        <div className="flex-shrink-0 mt-0.5">
          {isSet ? (
            <CheckCircle2 className="h-5 w-5 text-accent-success" />
          ) : (
            <XCircle className="h-5 w-5 text-text-muted" />
          )}
        </div>
        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium text-text-primary">{name}</span>
            {isSet ? (
              <span className="text-xs px-1.5 py-0.5 bg-accent-success/10 text-accent-success rounded">
                Connected
              </span>
            ) : (
              <span className="text-xs px-1.5 py-0.5 bg-bg-tertiary text-text-muted rounded">
                Not Set
              </span>
            )}
          </div>
          <p className="text-xs text-text-secondary mt-0.5">{description}</p>
          <div className="flex items-center gap-3 mt-1.5">
            <a
              href={docUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="text-xs text-accent-primary hover:text-accent-primary/80 flex items-center gap-1"
            >
              Get Key <ExternalLink className="h-3 w-3" />
            </a>
            {!editing && !isSet && (
              <button
                onClick={() => setEditing(true)}
                className="text-xs text-accent-primary hover:text-accent-primary/80"
              >
                Add Key
              </button>
            )}
            {!editing && isSet && (
              <>
                <button
                  onClick={() => setEditing(true)}
                  className="text-xs text-accent-primary hover:text-accent-primary/80"
                >
                  Update
                </button>
                <button
                  onClick={handleRemove}
                  disabled={deleting}
                  className="text-xs text-accent-danger hover:text-accent-danger/80 flex items-center gap-1"
                >
                  {deleting ? <Loader2 className="h-3 w-3 animate-spin" /> : <Trash2 className="h-3 w-3" />}
                  Remove
                </button>
              </>
            )}
          </div>
        </div>
      </div>

      {editing && (
        <div className="mt-3 flex items-center gap-2">
          <input
            type="password"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            placeholder={`Enter ${name} key...`}
            className="flex-1 bg-bg-tertiary border border-border rounded-md px-3 py-1.5 text-sm text-text-primary focus:outline-none focus:border-accent-primary font-mono"
            autoFocus
            onKeyDown={(e) => {
              if (e.key === 'Enter') handleSave();
              if (e.key === 'Escape') { setEditing(false); setValue(''); }
            }}
          />
          <button
            onClick={handleSave}
            disabled={saving || !value.trim()}
            className="flex items-center gap-1 px-3 py-1.5 bg-accent-primary text-on-accent rounded-md text-xs font-medium hover:bg-accent-primary/90 disabled:opacity-50"
          >
            {saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Save className="h-3 w-3" />}
            Save
          </button>
          <button
            onClick={() => { setEditing(false); setValue(''); setResult(null); }}
            className="px-3 py-1.5 text-text-muted hover:text-text-primary text-xs"
          >
            Cancel
          </button>
        </div>
      )}

      {result && (
        <div className={`mt-2 text-xs px-2 py-1 rounded ${
          result.ok
            ? 'text-accent-success bg-accent-success/10'
            : 'text-accent-danger bg-accent-danger/10'
        }`}>
          {result.message}
        </div>
      )}
    </div>
  );
}
