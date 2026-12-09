import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Card } from '../../components/ui/Card';
import { Input } from '../../components/ui/Input';
import { useNotify } from '../../context/NotificationContext';
import { Field, formatDate, LinkedInTabs } from './shared';

export default function LinkedInLeadLists() {
  const [lists, setLists] = useState(null);
  const [file, setFile] = useState(null);
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const notify = useNotify();
  const navigate = useNavigate();

  useEffect(() => {
    api.get('/linkedin/lists').then(setLists).catch((e) => notify({ type: 'error', message: e.message }));
  }, [notify]);

  async function upload(e) {
    e.preventDefault();
    if (!file) return;
    setBusy(true);
    try {
      const res = await api.uploadForm('/linkedin/lists', file, { name });
      const skipped = [
        res.invalid_rows ? `${res.invalid_rows} rows without a valid profile URL` : null,
        res.duplicate_rows ? `${res.duplicate_rows} duplicate rows` : null,
      ].filter(Boolean);
      notify({
        type: 'success',
        message: `Imported ${res.imported} leads (${res.existing} already known).${skipped.length ? ` Skipped ${skipped.join(' and ')}.` : ''}`,
      });
      navigate(`/linkedin/lists/${res.list_id}`);
    } catch (err) {
      notify({ type: 'error', message: err.message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="p-8 space-y-6">
      <div>
        <h1 className="text-2xl font-semibold">LinkedIn</h1>
        <p className="mt-1 text-sm text-gray-600">Upload lists of LinkedIn profiles to use in LinkedIn campaigns.</p>
      </div>
      <LinkedInTabs />

      <Card className="p-6">
        <h2 className="mb-4 text-lg font-semibold">Upload a list</h2>
        <form onSubmit={upload} className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <Field label="List name" hint="Defaults to the file name.">
              <Input value={name} onChange={(e) => setName(e.target.value)} />
            </Field>
            <Field label="CSV file" hint="Needs a LinkedIn URL column. First name, last name, company and title are picked up too.">
              <input
                type="file"
                accept=".csv,text/csv"
                required
                onChange={(e) => setFile(e.target.files?.[0] || null)}
                className="block w-full text-sm text-gray-700 file:mr-3 file:rounded-md file:border-0 file:bg-primary/10 file:px-3 file:py-2 file:text-primary"
              />
            </Field>
          </div>
          <p className="text-xs text-gray-500">
            Every other column is kept as a custom field you can use in message templates, for example {'{{industry}}'}.
          </p>
          <Button type="submit" disabled={busy || !file}>{busy ? 'Importing…' : 'Upload leads'}</Button>
        </form>
      </Card>

      {lists && lists.length > 0 && (
        <Card className="overflow-hidden p-0">
          <table className="w-full text-sm">
            <thead className="bg-gray-50 text-left text-xs uppercase tracking-wide text-gray-500">
              <tr>
                <th className="px-4 py-3 font-medium">List</th>
                <th className="px-4 py-3 font-medium">Leads</th>
                <th className="px-4 py-3 font-medium">Uploaded</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-gray-100">
              {lists.map((l) => (
                <tr key={l.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3">
                    <Link to={`/linkedin/lists/${l.id}`} className="font-medium text-primary hover:underline">{l.name}</Link>
                  </td>
                  <td className="px-4 py-3 text-gray-600">{l.lead_count}</td>
                  <td className="px-4 py-3 text-gray-600">{formatDate(l.created_at)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </div>
  );
}
