import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { useConfirm } from '../../context/ConfirmContext';
import { useNotify } from '../../context/NotificationContext';
import { LinkedInTabs } from './shared';

export default function LinkedInLeadListDetail() {
  const { id } = useParams();
  const [page, setPage] = useState(1);
  const [data, setData] = useState(null);
  const notify = useNotify();
  const confirm = useConfirm();
  const navigate = useNavigate();

  useEffect(() => {
    api.get(`/linkedin/lists/${id}?page=${page}`).then(setData).catch((e) => notify({ type: 'error', message: e.message }));
  }, [id, page, notify]);

  async function remove() {
    if (!(await confirm(`Delete the list "${data.name}"? Its leads stay available for other lists and campaigns.`))) return;
    try {
      await api.del(`/linkedin/lists/${id}`);
      navigate('/linkedin/lists');
    } catch (e) {
      notify({ type: 'error', message: e.message });
    }
  }

  if (!data) return <div className="p-8 text-sm text-gray-500">Loading…</div>;
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));

  return (
    <div className="p-8 space-y-6">
      <div className="flex items-start justify-between">
        <div>
          <Link to="/linkedin/lists" className="text-sm text-gray-500 hover:text-gray-800">Lead lists</Link>
          <h1 className="text-2xl font-semibold">{data.name}</h1>
          <p className="text-sm text-gray-600">{data.total} leads{data.file_name ? ` from ${data.file_name}` : ''}</p>
        </div>
        <Button variant="destructive" onClick={remove}>Delete list</Button>
      </div>
      <LinkedInTabs />
      <Card className="overflow-x-auto p-0">
        <table className="w-full text-sm">
          <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
            <tr>
              <th className="px-4 py-3 font-medium">Name</th>
              <th className="px-4 py-3 font-medium">Company</th>
              <th className="px-4 py-3 font-medium">Title</th>
              <th className="px-4 py-3 font-medium">Profile</th>
              <th className="px-4 py-3 font-medium">Custom fields</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {data.leads.map((l) => (
              <tr key={l.id}>
                <td className="px-4 py-2">{[l.first_name, l.last_name].filter(Boolean).join(' ') || '—'}</td>
                <td className="px-4 py-2 text-gray-600">{l.company || '—'}</td>
                <td className="px-4 py-2 text-gray-600">{l.title || '—'}</td>
                <td className="px-4 py-2">
                  <a href={l.profile_url} target="_blank" rel="noreferrer" className="text-primary hover:underline">
                    {l.profile_url.replace('https://www.linkedin.com', '')}
                  </a>
                </td>
                <td className="px-4 py-2 text-xs text-gray-500">
                  {Object.entries(l.custom_data || {}).map(([k, v]) => `${k}: ${v}`).join(' · ')}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      {pages > 1 && (
        <div className="flex items-center gap-3 text-sm">
          <Button variant="secondary" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
          <span className="text-gray-600">Page {page} of {pages}</span>
          <Button variant="secondary" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
        </div>
      )}
    </div>
  );
}
