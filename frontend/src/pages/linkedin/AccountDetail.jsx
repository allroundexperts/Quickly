import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { useConfirm } from '../../context/ConfirmContext';
import { useNotify } from '../../context/NotificationContext';
import ProxyForm from './ProxyForm';
import { Alert, Field, formatDate, LinkedInTabs, StatusBadge } from './shared';

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

function SettingsForm({ account, onSave }) {
  const [form, setForm] = useState({
    timezone: account.timezone,
    work_start: account.work_start,
    work_end: account.work_end,
    work_days: account.work_days,
    daily_invite_cap: account.daily_invite_cap,
    weekly_invite_cap: account.weekly_invite_cap,
    daily_message_cap: account.daily_message_cap,
    warmup_enabled: account.warmup_enabled,
  });
  const [busy, setBusy] = useState(false);
  const set = (k, num) => (e) => setForm((f) => ({ ...f, [k]: num ? Number(e.target.value) : e.target.value }));
  const toggleDay = (d) =>
    setForm((f) => ({ ...f, work_days: f.work_days.includes(d) ? f.work_days.filter((x) => x !== d) : [...f.work_days, d].sort() }));

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await onSave(form);
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid grid-cols-3 gap-3">
        <Field label="Timezone" hint="For example Asia/Karachi">
          <Input value={form.timezone} onChange={set('timezone')} required />
        </Field>
        <Field label="Work starts">
          <Input type="time" value={form.work_start} onChange={set('work_start')} required />
        </Field>
        <Field label="Work ends">
          <Input type="time" value={form.work_end} onChange={set('work_end')} required />
        </Field>
      </div>
      <div>
        <span className="text-sm font-medium text-gray-700">Working days</span>
        <div className="mt-1 flex gap-2">
          {DAYS.map((label, d) => (
            <button
              type="button"
              key={label}
              onClick={() => toggleDay(d)}
              className={`rounded-md border px-3 py-1 text-sm ${form.work_days.includes(d) ? 'border-primary bg-primary/10 text-primary' : 'border-gray-300 text-gray-600'}`}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="grid grid-cols-3 gap-3">
        <Field label="Connection requests per day" hint="Community-reported safe pace: 10 to 25.">
          <Input type="number" min={0} max={100} value={form.daily_invite_cap} onChange={set('daily_invite_cap', true)} />
        </Field>
        <Field label="Connection requests per week" hint="LinkedIn's limit is about 100.">
          <Input type="number" min={0} max={200} value={form.weekly_invite_cap} onChange={set('weekly_invite_cap', true)} />
        </Field>
        <Field label="Messages per day">
          <Input type="number" min={0} max={150} value={form.daily_message_cap} onChange={set('daily_message_cap', true)} />
        </Field>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={form.warmup_enabled}
          onChange={(e) => setForm((f) => ({ ...f, warmup_enabled: e.target.checked }))}
          className="rounded border-gray-300 text-primary"
        />
        Warmup: start at 5 requests a day and add 2 a day until the daily cap
      </label>
      <Button type="submit" disabled={busy}>{busy ? 'Saving…' : 'Save settings'}</Button>
    </form>
  );
}

export default function LinkedInAccountDetail() {
  const { id } = useParams();
  const [account, setAccount] = useState(null);
  const [error, setError] = useState(null);
  const [checking, setChecking] = useState(false);
  const notify = useNotify();
  const confirm = useConfirm();
  const navigate = useNavigate();

  useEffect(() => {
    api.get(`/linkedin/accounts/${id}`).then(setAccount).catch((e) => setError(e.message));
  }, [id]);

  async function run(fn, success) {
    try {
      const updated = await fn();
      if (updated) setAccount(updated);
      if (success) notify({ type: 'success', message: success });
    } catch (e) {
      notify({ type: 'error', message: e.message });
    }
  }

  async function recheck() {
    setChecking(true);
    await run(() => api.post(`/linkedin/accounts/${id}/proxy-check`, {}));
    setChecking(false);
  }

  async function remove() {
    const ok = await confirm(`Remove ${account.name}? This deletes its saved session, browser profile and settings. LinkedIn itself is not touched.`);
    if (!ok) return;
    await run(async () => {
      await api.del(`/linkedin/accounts/${id}`);
      navigate('/linkedin/accounts');
    });
  }

  if (error) return <div className="p-8 text-sm text-red-600">{error}</div>;
  if (!account) return <div className="p-8 text-sm text-gray-500">Loading…</div>;

  const proxyOk = Boolean(account.proxy_ip);
  const canSignIn = proxyOk && account.status !== 'restricted';

  return (
    <div className="p-8 space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <Link to="/linkedin/accounts" className="text-sm text-gray-500 hover:text-gray-800">LinkedIn accounts</Link>
          <h1 className="text-2xl font-semibold">{account.name}</h1>
          {account.profile_name && <p className="text-sm text-gray-600">{account.profile_name}</p>}
        </div>
        <div className="flex gap-2">
          {account.status === 'active' && (
            <Button variant="secondary" onClick={() => run(() => api.post(`/linkedin/accounts/${id}/pause`, {}), 'Account paused')}>Pause</Button>
          )}
          {account.status === 'paused' && (
            <Button variant="secondary" onClick={() => run(() => api.post(`/linkedin/accounts/${id}/resume`, {}), 'Account resumed')}>Resume</Button>
          )}
          {canSignIn && (
            <Button as={Link} to={`/linkedin/accounts/${id}/login`}>
              {account.has_session ? 'Sign in again' : 'Sign in to LinkedIn'}
            </Button>
          )}
        </div>
      </div>
      <LinkedInTabs />

      <Card className="space-y-3 p-6">
        <div className="flex items-center gap-3">
          <StatusBadge status={account.status} />
          {account.session_saved_at && <span className="text-xs text-gray-500">Session saved {formatDate(account.session_saved_at)}</span>}
        </div>
        {account.status_reason && <Alert tone="error">{account.status_reason}</Alert>}
        {account.status === 'pending_login' && proxyOk && (
          <Alert>The proxy works. Next, sign in to LinkedIn through it with the button above.</Alert>
        )}
        <div className="flex items-center justify-between text-sm">
          <span>
            Proxy exit:{' '}
            {proxyOk ? <strong>{account.proxy_ip} ({account.proxy_country || 'unknown country'})</strong> : <span className="text-gray-500">not verified</span>}
            {account.proxy_checked_at && <span className="text-xs text-gray-500"> · checked {formatDate(account.proxy_checked_at)}</span>}
          </span>
          <Button variant="secondary" size="sm" onClick={recheck} disabled={checking}>
            {checking ? 'Testing…' : 'Test proxy again'}
          </Button>
        </div>
      </Card>

      <Card className="p-6">
        <h2 className="mb-4 text-lg font-semibold">Limits and working hours</h2>
        <SettingsForm
          key={account.id}
          account={account}
          onSave={(form) => run(() => api.patch(`/linkedin/accounts/${id}`, form), 'Settings saved')}
        />
      </Card>

      <Card className="p-6">
        <h2 className="mb-4 text-lg font-semibold">Proxy</h2>
        <ProxyForm
          key={`${account.id}-${account.proxy_host}`}
          initial={account}
          submitLabel="Save and test proxy"
          onSubmit={(form) => {
            const body = { ...form };
            if (!body.proxy_password) delete body.proxy_password;
            return run(() => api.patch(`/linkedin/accounts/${id}`, body), 'Proxy saved');
          }}
        />
      </Card>

      <Card className="flex items-center justify-between p-6">
        <div>
          <h2 className="text-lg font-semibold">Remove account</h2>
          <p className="text-sm text-gray-600">Deletes the saved session, browser profile and settings. LinkedIn is not touched.</p>
        </div>
        <Button variant="destructive" onClick={remove}>Remove</Button>
      </Card>
    </div>
  );
}
