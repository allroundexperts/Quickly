import { useCallback, useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { useConfirm } from '../../context/ConfirmContext';
import { useNotify } from '../../context/NotificationContext';
import {
  ACTION_LABELS,
  Alert,
  CampaignBadge,
  formatDate,
  LEAD_STATES,
  LinkedInTabs,
  pct,
  StatusBadge,
} from './shared';

const NOTE_MAX = 300;
const VARIABLES = ['{{first_name}}', '{{last_name}}', '{{company}}', '{{title}}'];
const textareaClass =
  'w-full rounded-md border border-gray-300 px-3 py-2 text-sm focus:border-primary focus:outline-none focus:ring-1 focus:ring-primary';

function Stat({ label, value, sub }) {
  return (
    <Card className="p-4">
      <div className="text-xs uppercase tracking-wide text-gray-500">{label}</div>
      <div className="mt-1 text-2xl font-semibold">{value}</div>
      {sub && <div className="text-xs text-gray-500">{sub}</div>}
    </Card>
  );
}

function StepEditor({ step, index, campaignId, onChange, onRemove }) {
  const [preview, setPreview] = useState(null);
  const isConnect = step.step_type === 'connect';
  const length = (step.body || '').length;

  async function showPreview() {
    const res = await api.post('/linkedin/preview', { body: step.body || '', campaign_id: campaignId });
    setPreview(res.text);
  }

  return (
    <div className="rounded-md border border-gray-200 p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="text-sm font-semibold">
          {isConnect ? '1. Connection request' : `${index + 1}. Message ${index}`}
        </div>
        <div className="flex items-center gap-3 text-sm text-gray-600">
          {!isConnect && (
            <label className="flex items-center gap-2">
              Send
              <Input
                type="number"
                min={0}
                max={90}
                className="h-8 w-20"
                value={step.wait_days}
                onChange={(e) => onChange({ ...step, wait_days: Math.max(0, Number(e.target.value) || 0) })}
              />
              {index === 1 ? 'days after they accept' : 'days after the previous message'}
            </label>
          )}
          {!isConnect && (
            <button type="button" className="text-red-600 hover:underline" onClick={onRemove}>Remove</button>
          )}
        </div>
      </div>
      <textarea
        className={textareaClass}
        rows={isConnect ? 3 : 5}
        maxLength={isConnect ? NOTE_MAX : 8000}
        placeholder={isConnect ? 'Optional note. Leave empty to send the request without a note.' : 'Message text'}
        value={step.body || ''}
        onChange={(e) => onChange({ ...step, body: e.target.value })}
      />
      <div className="mt-1 flex items-center justify-between text-xs text-gray-500">
        <span>
          {isConnect ? `${length}/${NOTE_MAX} characters. ` : ''}
          {isConnect ? 'Requests without a note are often accepted just as well.' : 'Stops automatically if they reply.'}
        </span>
        <button type="button" className="text-primary hover:underline" onClick={showPreview}>Preview</button>
      </div>
      {preview !== null && (
        <div className="mt-2 whitespace-pre-wrap rounded-md bg-gray-50 p-3 text-sm text-gray-800">
          {preview || <span className="text-gray-500">(no note)</span>}
        </div>
      )}
    </div>
  );
}

export default function LinkedInCampaignDetail() {
  const { id } = useParams();
  const navigate = useNavigate();
  const notify = useNotify();
  const confirm = useConfirm();
  const [campaign, setCampaign] = useState(null);
  const [name, setName] = useState('');
  const [steps, setSteps] = useState([]);
  const [accountIds, setAccountIds] = useState([]);
  const [dirty, setDirty] = useState(false);
  const [accounts, setAccounts] = useState([]);
  const [lists, setLists] = useState([]);
  const [listId, setListId] = useState('');
  const [leads, setLeads] = useState(null);
  const [stateFilter, setStateFilter] = useState('');
  const [page, setPage] = useState(1);
  const [activity, setActivity] = useState([]);
  const [saving, setSaving] = useState(false);

  const apply = useCallback((c) => {
    setCampaign(c);
    setName(c.name);
    setSteps(c.steps);
    setAccountIds(c.account_ids);
    setDirty(false);
  }, []);

  const fail = useCallback((e) => notify({ type: 'error', message: e.message }), [notify]);

  const loadLeads = useCallback(() => {
    const q = new URLSearchParams({ page: String(page), page_size: '50' });
    if (stateFilter) q.set('state', stateFilter);
    api.get(`/linkedin/campaigns/${id}/leads?${q}`).then(setLeads).catch(fail);
  }, [id, page, stateFilter, fail]);

  const loadActivity = useCallback(() => {
    api.get(`/linkedin/activity?campaign_id=${id}&limit=50`).then(setActivity).catch(fail);
  }, [id, fail]);

  useEffect(() => {
    api.get(`/linkedin/campaigns/${id}`).then(apply).catch(fail);
    api.get('/linkedin/accounts').then(setAccounts).catch(fail);
    api.get('/linkedin/lists').then(setLists).catch(fail);
    loadActivity();
  }, [id, apply, fail, loadActivity]);

  useEffect(() => { loadLeads(); }, [loadLeads]);

  function edit(fn) {
    fn();
    setDirty(true);
  }

  async function save() {
    setSaving(true);
    try {
      apply(await api.put(`/linkedin/campaigns/${id}`, { name, steps, account_ids: accountIds }));
      notify({ type: 'success', message: 'Campaign saved.' });
      return true;
    } catch (e) {
      fail(e);
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function start() {
    if (dirty && !(await save())) return;
    try {
      apply(await api.post(`/linkedin/campaigns/${id}/start`));
      notify({ type: 'success', message: 'Campaign started. Accounts work it during their working hours.' });
    } catch (e) {
      fail(e);
    }
  }

  async function pause() {
    try {
      apply(await api.post(`/linkedin/campaigns/${id}/pause`));
    } catch (e) {
      fail(e);
    }
  }

  async function remove() {
    if (!(await confirm(`Delete the campaign "${campaign.name}"? Its progress and history are removed.`))) return;
    try {
      await api.del(`/linkedin/campaigns/${id}`);
      navigate('/linkedin/campaigns');
    } catch (e) {
      fail(e);
    }
  }

  async function addList() {
    if (!listId) return;
    try {
      const res = await api.post(`/linkedin/campaigns/${id}/leads`, { list_id: Number(listId) });
      notify({
        type: 'success',
        message: `Added ${res.added} leads${res.already_in_campaign ? ` (${res.already_in_campaign} were already in the campaign)` : ''}.`,
      });
      setListId('');
      apply(await api.get(`/linkedin/campaigns/${id}`));
      loadLeads();
    } catch (e) {
      fail(e);
    }
  }

  if (!campaign) return <div className="p-8 text-sm text-gray-500">Loading…</div>;
  const s = campaign.stats;
  const pages = leads ? Math.max(1, Math.ceil(leads.total / leads.page_size)) : 1;

  return (
    <div className="p-8 space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <Link to="/linkedin/campaigns" className="text-sm text-primary hover:underline">← LinkedIn campaigns</Link>
          <div className="mt-1 flex items-center gap-3">
            <h1 className="text-2xl font-semibold">{campaign.name}</h1>
            <CampaignBadge status={campaign.status} />
          </div>
        </div>
        <div className="flex gap-2">
          {campaign.status === 'active' ? (
            <Button variant="outline" onClick={pause}>Pause</Button>
          ) : (
            <Button onClick={start}>{campaign.status === 'paused' ? 'Resume' : 'Start campaign'}</Button>
          )}
          <Button variant="secondary" onClick={remove}>Delete</Button>
        </div>
      </div>
      <LinkedInTabs />

      <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
        <Stat label="Leads" value={s.total} sub={`${s.by_state.queued} waiting`} />
        <Stat label="Requests sent" value={s.invited} />
        <Stat label="Accepted" value={s.accepted} sub={`${pct(s.accepted, s.invited)} of requests · ${s.connected} connected in all`} />
        <Stat label="Replied" value={s.replied} sub={`${pct(s.replied, s.connected)} of connections`} />
        <Stat label="Failed or skipped" value={s.by_state.failed + s.by_state.skipped} />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="space-y-4 p-6 lg:col-span-2">
          <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">Sequence</h2>
            <div className="text-xs text-gray-500">Variables: {VARIABLES.join(' ')} and any CSV column, like {'{{industry}}'}</div>
          </div>
          <label className="block space-y-1">
            <span className="text-sm font-medium text-gray-700">Campaign name</span>
            <Input value={name} onChange={(e) => edit(() => setName(e.target.value))} />
          </label>
          {steps.map((step, i) => (
            <StepEditor
              key={i}
              step={step}
              index={i}
              campaignId={Number(id)}
              onChange={(next) => edit(() => setSteps(steps.map((x, j) => (j === i ? next : x))))}
              onRemove={() => edit(() => setSteps(steps.filter((_, j) => j !== i)))}
            />
          ))}
          <div className="flex items-center justify-between">
            <Button
              variant="outline"
              size="sm"
              disabled={steps.length >= 10}
              onClick={() => edit(() => setSteps([...steps, { step_type: 'message', wait_days: 3, body: '' }]))}
            >
              Add follow-up message
            </Button>
            <Button onClick={save} disabled={!dirty || saving}>{saving ? 'Saving…' : 'Save changes'}</Button>
          </div>
          {campaign.status === 'active' && dirty && (
            <Alert>Changes apply to leads from their next step on. Messages already sent are not changed.</Alert>
          )}
        </Card>

        <div className="space-y-6">
          <Card className="space-y-3 p-6">
            <h2 className="text-lg font-semibold">Sending accounts</h2>
            <p className="text-xs text-gray-500">
              Leads are shared out between these accounts. Each lead stays with the account that sent its request.
            </p>
            {accounts.length === 0 && (
              <p className="text-sm text-gray-600">
                No accounts yet. <Link to="/linkedin/accounts" className="text-primary hover:underline">Add one</Link>.
              </p>
            )}
            {accounts.map((a) => (
              <label key={a.id} className="flex items-center justify-between gap-2 text-sm">
                <span className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={accountIds.includes(a.id)}
                    onChange={(e) =>
                      edit(() =>
                        setAccountIds(e.target.checked ? [...accountIds, a.id] : accountIds.filter((x) => x !== a.id)),
                      )
                    }
                  />
                  {a.name}
                </span>
                <StatusBadge status={a.status} />
              </label>
            ))}
            {dirty && <p className="text-xs text-gray-500">Save changes to apply.</p>}
          </Card>

          <Card className="space-y-3 p-6">
            <h2 className="text-lg font-semibold">Add leads</h2>
            {lists.length === 0 ? (
              <p className="text-sm text-gray-600">
                <Link to="/linkedin/lists" className="text-primary hover:underline">Upload a lead list</Link> first.
              </p>
            ) : (
              <div className="flex gap-2">
                <select
                  className="h-10 flex-1 rounded-md border border-gray-300 px-2 text-sm"
                  value={listId}
                  onChange={(e) => setListId(e.target.value)}
                >
                  <option value="">Choose a list…</option>
                  {lists.map((l) => (
                    <option key={l.id} value={l.id}>{l.name} ({l.lead_count})</option>
                  ))}
                </select>
                <Button onClick={addList} disabled={!listId}>Add</Button>
              </div>
            )}
            <p className="text-xs text-gray-500">People already being contacted by another campaign are skipped.</p>
          </Card>
        </div>
      </div>

      <Card className="overflow-hidden p-0">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-gray-100 px-4 py-3">
          <h2 className="text-lg font-semibold">Leads</h2>
          <div className="flex flex-wrap gap-1 text-xs">
            {[['', 'All'], ...Object.entries(LEAD_STATES)].map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => { setStateFilter(key); setPage(1); }}
                className={`rounded-full px-2.5 py-1 ${stateFilter === key ? 'bg-primary text-white' : 'bg-gray-100 text-gray-700 hover:bg-gray-200'}`}
              >
                {label}{key ? ` ${s.by_state[key] ?? 0}` : ` ${s.total}`}
              </button>
            ))}
          </div>
        </div>
        <table className="w-full text-sm">
          <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
            <tr>
              <th className="px-4 py-3 font-medium">Lead</th>
              <th className="px-4 py-3 font-medium">State</th>
              <th className="px-4 py-3 font-medium">Account</th>
              <th className="px-4 py-3 font-medium">Next step</th>
              <th className="px-4 py-3 font-medium">Note</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {leads?.leads.map((cl) => (
              <tr key={cl.id}>
                <td className="px-4 py-3">
                  <a href={cl.lead.profile_url} target="_blank" rel="noreferrer" className="text-primary hover:underline">
                    {cl.lead.name || cl.lead.profile_url.replace('https://www.linkedin.com/in/', '')}
                  </a>
                  {cl.lead.company && <div className="text-xs text-gray-500">{cl.lead.company}</div>}
                </td>
                <td className="px-4 py-3">{LEAD_STATES[cl.state] || cl.state}</td>
                <td className="px-4 py-3 text-gray-600">{cl.account || '–'}</td>
                <td className="px-4 py-3 text-gray-600">
                  {['connected', 'messaging'].includes(cl.state) && cl.next_action_at
                    ? `Message ${cl.current_step} after ${formatDate(cl.next_action_at)}`
                    : cl.state === 'invited'
                      ? `Waiting for accept since ${formatDate(cl.invited_at)}`
                      : '–'}
                </td>
                <td className="px-4 py-3 text-xs text-red-700">{cl.error || ''}</td>
              </tr>
            ))}
            {leads && leads.leads.length === 0 && (
              <tr><td colSpan={5} className="px-4 py-6 text-center text-gray-500">No leads here.</td></tr>
            )}
          </tbody>
        </table>
        {pages > 1 && (
          <div className="flex items-center justify-end gap-2 border-t border-gray-100 px-4 py-2 text-sm">
            <Button size="sm" variant="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <span>Page {page} of {pages}</span>
            <Button size="sm" variant="secondary" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        )}
      </Card>

      <Card className="overflow-hidden p-0">
        <div className="flex items-center justify-between border-b border-gray-100 px-4 py-3">
          <h2 className="text-lg font-semibold">Recent activity</h2>
          <button type="button" className="text-sm text-primary hover:underline" onClick={() => { loadActivity(); loadLeads(); }}>
            Refresh
          </button>
        </div>
        {activity.length === 0 ? (
          <p className="px-4 py-6 text-sm text-gray-500">Nothing sent yet.</p>
        ) : (
          <ul className="divide-y divide-gray-100 text-sm">
            {activity.map((a) => (
              <li key={a.id} className="flex items-start justify-between gap-4 px-4 py-2">
                <div>
                  <span className="font-medium">{ACTION_LABELS[a.action_type] || a.action_type}</span>
                  {a.lead && <span className="text-gray-600"> to {a.lead}</span>}
                  <span className="text-gray-500"> by {a.account}</span>
                  {a.status !== 'done' && (
                    <span className={a.status === 'failed' ? 'text-red-700' : 'text-gray-500'}>
                      {' '}({a.status}{a.error ? `: ${a.error}` : a.payload?.reason ? `: ${a.payload.reason}` : ''})
                    </span>
                  )}
                </div>
                <span className="shrink-0 text-xs text-gray-500">{formatDate(a.at)}</span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
