import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { useNotify } from '../../context/NotificationContext';
import { CampaignBadge, LinkedInTabs, pct } from './shared';

export default function LinkedInCampaigns() {
  const [campaigns, setCampaigns] = useState(null);
  const [name, setName] = useState('');
  const [adding, setAdding] = useState(false);
  const notify = useNotify();
  const navigate = useNavigate();

  useEffect(() => {
    api.get('/linkedin/campaigns').then(setCampaigns).catch((e) => notify({ type: 'error', message: e.message }));
  }, [notify]);

  async function create(e) {
    e.preventDefault();
    try {
      const c = await api.post('/linkedin/campaigns', { name });
      navigate(`/linkedin/campaigns/${c.id}`);
    } catch (err) {
      notify({ type: 'error', message: err.message });
    }
  }

  return (
    <div className="p-8 space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <h1 className="text-2xl font-semibold">LinkedIn</h1>
          <p className="mt-1 text-sm text-gray-600">
            Campaigns send connection requests, then follow-up messages once a request is accepted.
          </p>
        </div>
        {!adding && <Button onClick={() => setAdding(true)}>New campaign</Button>}
      </div>
      <LinkedInTabs />

      {adding && (
        <Card className="max-w-xl p-6">
          <form onSubmit={create} className="flex items-end gap-3">
            <label className="flex-1 space-y-1">
              <span className="text-sm font-medium text-gray-700">Campaign name</span>
              <Input value={name} onChange={(e) => setName(e.target.value)} required autoFocus />
            </label>
            <Button type="submit">Create</Button>
            <Button type="button" variant="secondary" onClick={() => setAdding(false)}>Cancel</Button>
          </form>
        </Card>
      )}

      {campaigns && campaigns.length === 0 && !adding && (
        <Card className="p-6 text-sm text-gray-600">No LinkedIn campaigns yet. Create one to start reaching out.</Card>
      )}
      {campaigns && campaigns.length > 0 && (
        <Card className="overflow-hidden p-0">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3 font-medium">Campaign</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Leads</th>
                <th className="px-4 py-3 font-medium">Requests sent</th>
                <th className="px-4 py-3 font-medium">Accepted</th>
                <th className="px-4 py-3 font-medium">Connected</th>
                <th className="px-4 py-3 font-medium">Replied</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {campaigns.map((c) => (
                <tr key={c.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3">
                    <Link to={`/linkedin/campaigns/${c.id}`} className="font-medium text-primary hover:underline">{c.name}</Link>
                  </td>
                  <td className="px-4 py-3"><CampaignBadge status={c.status} /></td>
                  <td className="px-4 py-3 text-gray-600">{c.stats.total}</td>
                  <td className="px-4 py-3 text-gray-600">{c.stats.invited}</td>
                  <td className="px-4 py-3 text-gray-600">{c.stats.accepted} ({pct(c.stats.accepted, c.stats.invited)})</td>
                  <td className="px-4 py-3 text-gray-600">{c.stats.connected}</td>
                  <td className="px-4 py-3 text-gray-600">{c.stats.replied} ({pct(c.stats.replied, c.stats.connected)})</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
