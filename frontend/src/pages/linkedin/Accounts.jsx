import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { useNotify } from '../../context/NotificationContext';
import ProxyForm from './ProxyForm';
import { LinkedInTabs, StatusBadge } from './shared';

export default function LinkedInAccounts() {
  const [accounts, setAccounts] = useState(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState(null);
  const [usage, setUsage] = useState({});
  const notify = useNotify();
  const navigate = useNavigate();

  useEffect(() => {
    api.get('/linkedin/accounts').then(setAccounts).catch((e) => setError(e.message));
    api
      .get('/linkedin/usage')
      .then((rows) => setUsage(Object.fromEntries(rows.map((u) => [u.account_id, u]))))
      .catch(() => {});
  }, []);

  async function create(form) {
    try {
      const account = await api.post('/linkedin/accounts', form);
      navigate(`/linkedin/accounts/${account.id}`);
    } catch (e) {
      notify({ type: 'error', message: e.message });
    }
  }

  return (
    <div className="p-8 space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-semibold">LinkedIn</h1>
          <p className="mt-1 text-sm text-gray-600">Each account runs through its own residential proxy and browser profile.</p>
        </div>
        {!adding && <Button onClick={() => setAdding(true)}>Add account</Button>}
      </div>
      <LinkedInTabs />

      {adding && (
        <Card className="max-w-2xl p-6">
          <div className="mb-4 flex items-center justify-between">
            <h2 className="text-lg font-semibold">Add a LinkedIn account</h2>
            <button className="text-sm text-gray-500 hover:text-gray-800" onClick={() => setAdding(false)}>Cancel</button>
          </div>
          <p className="mb-4 text-sm text-gray-600">
            Enter the proxy this account will always use. Quickly tests it, then you sign in to LinkedIn through it.
          </p>
          <ProxyForm submitLabel="Save and test proxy" onSubmit={create} />
        </Card>
      )}

      {error && <p className="text-sm text-red-600">{error}</p>}
      {accounts && accounts.length === 0 && !adding && (
        <Card className="p-6 text-sm text-gray-600">No LinkedIn accounts yet. Add one to get started.</Card>
      )}
      {accounts && accounts.length > 0 && (
        <Card className="overflow-hidden p-0">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3 font-medium">Name</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Proxy exit</th>
                <th className="px-4 py-3 font-medium">Requests today</th>
                <th className="px-4 py-3 font-medium">Messages today</th>
                <th className="px-4 py-3 font-medium">Working hours</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {accounts.map((a) => (
                <tr key={a.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3">
                    <Link to={`/linkedin/accounts/${a.id}`} className="font-medium text-primary hover:underline">{a.name}</Link>
                  </td>
                  <td className="px-4 py-3"><StatusBadge status={a.status} /></td>
                  <td className="px-4 py-3 text-gray-600">{a.proxy_ip ? `${a.proxy_ip} (${a.proxy_country || '?'})` : 'Not verified'}</td>
                  <td className="px-4 py-3 text-gray-600">
                    {usage[a.id] ? `${usage[a.id].invites_today} of ${usage[a.id].invites_today + usage[a.id].invite_budget}` : '–'}
                    <div className="text-xs text-gray-400">cap {a.daily_invite_cap}/day, {a.weekly_invite_cap}/week</div>
                  </td>
                  <td className="px-4 py-3 text-gray-600">
                    {usage[a.id] ? `${usage[a.id].messages_today} of ${usage[a.id].messages_today + usage[a.id].message_budget}` : '–'}
                  </td>
                  <td className="px-4 py-3 text-gray-600">{a.work_start} to {a.work_end} {a.timezone}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
