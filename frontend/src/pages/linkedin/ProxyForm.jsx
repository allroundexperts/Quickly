import { useState } from 'react';
import { Button } from '../../components/ui/Button';
import { Input } from '../../components/ui/Input';
import { Field } from './shared';

/** Name and residential proxy for a LinkedIn account. */
export default function ProxyForm({ initial = {}, submitLabel, onSubmit }) {
  const [form, setForm] = useState({
    name: initial.name || '',
    proxy_protocol: initial.proxy_protocol || 'http',
    proxy_host: initial.proxy_host || '',
    proxy_port: initial.proxy_port || '',
    proxy_username: initial.proxy_username || '',
    proxy_password: '',
  });
  const [busy, setBusy] = useState(false);
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  async function submit(e) {
    e.preventDefault();
    setBusy(true);
    try {
      await onSubmit({ ...form, proxy_port: Number(form.proxy_port) });
      setForm((f) => ({ ...f, proxy_password: '' }));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <Field label="Account name" hint="Only shown in Quickly, for example the person's name.">
        <Input value={form.name} onChange={set('name')} required maxLength={255} />
      </Field>
      <div className="grid grid-cols-[120px_1fr_110px] gap-3">
        <Field label="Protocol">
          <select value={form.proxy_protocol} onChange={set('proxy_protocol')} className="h-10 w-full rounded-md border border-gray-300 bg-white px-3 text-sm">
            <option value="http">HTTP</option>
            <option value="https">HTTPS</option>
            <option value="socks5">SOCKS5</option>
          </select>
        </Field>
        <Field label="Proxy host">
          <Input value={form.proxy_host} onChange={set('proxy_host')} placeholder="gate.provider.com" required />
        </Field>
        <Field label="Port">
          <Input type="number" min={1} max={65535} value={form.proxy_port} onChange={set('proxy_port')} required />
        </Field>
      </div>
      <div className="grid grid-cols-2 gap-3">
        <Field label="Proxy username">
          <Input value={form.proxy_username} onChange={set('proxy_username')} autoComplete="off" />
        </Field>
        <Field label="Proxy password" hint={initial.has_proxy_password ? 'Leave empty to keep the saved password.' : undefined}>
          <Input type="password" value={form.proxy_password} onChange={set('proxy_password')} autoComplete="new-password" />
        </Field>
      </div>
      <p className="text-xs text-gray-500">
        Use a sticky residential IP in the account's usual country, and never share one proxy between accounts. The
        password is stored encrypted.
      </p>
      <Button type="submit" disabled={busy}>{busy ? 'Testing proxy…' : submitLabel}</Button>
    </form>
  );
}
