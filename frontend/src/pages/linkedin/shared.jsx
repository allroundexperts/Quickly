import { NavLink } from 'react-router-dom';

export const STATUS = {
  active: { label: 'Active', className: 'bg-green-100 text-green-800' },
  pending_login: { label: 'Needs sign-in', className: 'bg-gray-100 text-gray-700' },
  paused: { label: 'Paused', className: 'bg-yellow-100 text-yellow-800' },
  needs_relogin: { label: 'Needs sign-in again', className: 'bg-orange-100 text-orange-800' },
  restricted: { label: 'Restricted', className: 'bg-red-100 text-red-800' },
};

export function StatusBadge({ status }) {
  const s = STATUS[status] || { label: status, className: 'bg-gray-100 text-gray-700' };
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${s.className}`}>{s.label}</span>;
}

export function LinkedInTabs() {
  const tab = ({ isActive }) =>
    `px-3 py-2 text-sm border-b-2 -mb-px ${isActive ? 'border-primary text-primary font-semibold' : 'border-transparent text-gray-600 hover:text-gray-900'}`;
  return (
    <div className="flex gap-2 border-b border-gray-200 dark:border-gray-700">
      <NavLink to="/linkedin/campaigns" className={tab}>Campaigns</NavLink>
      <NavLink to="/linkedin/accounts" className={tab}>Accounts</NavLink>
      <NavLink to="/linkedin/lists" className={tab}>Lead lists</NavLink>
    </div>
  );
}

export function Field({ label, hint, children }) {
  return (
    <label className="block space-y-1">
      <span className="text-sm font-medium text-gray-700">{label}</span>
      {children}
      {hint && <span className="block text-xs text-gray-500">{hint}</span>}
    </label>
  );
}

export function Alert({ tone = 'info', children }) {
  const styles = {
    info: 'border-primary/30 bg-primary/10 text-gray-800',
    error: 'border-red-200 bg-red-50 text-red-800',
    success: 'border-green-200 bg-green-50 text-green-800',
  }[tone];
  return <div className={`rounded-md border px-4 py-3 text-sm ${styles}`}>{children}</div>;
}

export function formatDate(value) {
  if (!value) return '';
  const d = new Date(value.endsWith?.('Z') || value.includes?.('+') ? value : `${value}Z`);
  return d.toLocaleString();
}

export const CAMPAIGN_STATUS = {
  draft: { label: 'Draft', className: 'bg-gray-100 text-gray-700' },
  active: { label: 'Running', className: 'bg-green-100 text-green-800' },
  paused: { label: 'Paused', className: 'bg-yellow-100 text-yellow-800' },
  finished: { label: 'Finished', className: 'bg-blue-100 text-blue-800' },
};

export function CampaignBadge({ status }) {
  const s = CAMPAIGN_STATUS[status] || { label: status, className: 'bg-gray-100 text-gray-700' };
  return <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${s.className}`}>{s.label}</span>;
}

export const LEAD_STATES = {
  queued: 'Queued',
  invited: 'Request sent',
  connected: 'Connected',
  messaging: 'In sequence',
  replied: 'Replied',
  finished: 'Finished',
  failed: 'Failed',
  skipped: 'Skipped',
};

export const ACTION_LABELS = {
  invite: 'Connection request',
  message: 'Message',
  check_accepts: 'Checked new connections',
};

export function pct(part, whole) {
  return whole ? `${Math.round((100 * part) / whole)}%` : '–';
}
