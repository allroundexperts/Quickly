import { useState, useEffect, useRef } from 'react';
import { api } from '../api';
import { useNotify } from '../context/NotificationContext';
import { Button } from './ui/Button';
import { Card } from './ui/Card';

const MAX_TEST_EMAILS = 10;

const STATUS_ICON = {
  valid:   { icon: '✓', label: 'Send',          cls: 'text-green-600 font-semibold' },
  invalid: { icon: '✗', label: 'Skip',          cls: 'text-red-500 font-semibold' },
  risky:   { icon: '⚠', label: 'Skip (risky)',  cls: 'text-yellow-600 font-semibold' },
  unknown: { icon: '?', label: 'Allow through', cls: 'text-gray-500' },
};

export default function EmailVerificationSettings() {
  const notify = useNotify();

  // ── core settings ──────────────────────────────────────────────────────────
  const [expanded,          setExpanded]          = useState(false);
  const [enabled,           setEnabled]           = useState(false);
  const [provider,          setProvider]          = useState('mailtester_ninja');
  const [apiKey,            setApiKey]            = useState('');
  const [apiKeyMasked,      setApiKeyMasked]      = useState('');
  const [providers,         setProviders]         = useState([]);
  const [saving,            setSaving]            = useState(false);
  const savedStateRef       = useRef(null); // snapshot of last-saved fields
  const [testing,           setTesting]           = useState(false);
  const [testResult,        setTestResult]        = useState(null);
  // Tracks whether the current saved credentials have been successfully tested
  const [connectionTested,  setConnectionTested]  = useState(false);
  const [credsChanged,      setCredsChanged]      = useState(false); // unsaved cred change

  // ── custom provider ────────────────────────────────────────────────────────
  const [customUrl,          setCustomUrl]          = useState('');
  const [customField,        setCustomField]        = useState('');
  const [customValidValues,  setCustomValidValues]  = useState('');
  const [customInvalidValues,setCustomInvalidValues]= useState('');
  const [customMethod,       setCustomMethod]       = useState('GET');
  const [customHeaders,      setCustomHeaders]      = useState([]); // [{ key, value }]
  const [customBody,         setCustomBody]         = useState('');
  const [minInterval,        setMinInterval]        = useState('2');
  const [skipUnknown,        setSkipUnknown]        = useState(false);
  const [skipCatchAll,       setSkipCatchAll]       = useState(false);

  // ── probe ──────────────────────────────────────────────────────────────────
  const [probeEmail,  setProbeEmail]  = useState('');
  const [probing,     setProbing]     = useState(false);
  const [probeResult, setProbeResult] = useState(null);  // { email, response }

  // ── run-test ───────────────────────────────────────────────────────────────
  const [extraEmails,       setExtraEmails]       = useState('');
  const [customTesting,     setCustomTesting]     = useState(false);
  const [customTestResults, setCustomTestResults] = useState(null);

  // ── load saved settings ────────────────────────────────────────────────────
  useEffect(() => {
    api.get('/settings/email-verification').then(data => {
      const p   = data.provider || 'mailtester_ninja';
      const cu  = data.custom_url || '';
      const cf  = data.custom_field_path || '';
      const cvv = (data.custom_valid_values || []).join(', ');
      const civ = (data.custom_invalid_values || []).join(', ');
      const cm  = data.custom_method || 'GET';
      const ch  = Object.entries(data.custom_headers || {}).map(([key, value]) => ({ key, value: String(value) }));
      const cb  = data.custom_body || '';
      const mi  = String(data.min_interval_seconds ?? 2);
      setEnabled(data.enabled || false);
      setProvider(p);
      setApiKeyMasked(data.api_key_masked || '');
      setProviders(data.providers || []);
      setCustomUrl(cu);
      setCustomField(cf);
      setCustomValidValues(cvv);
      setCustomInvalidValues(civ);
      setCustomMethod(cm);
      setCustomHeaders(ch);
      setCustomBody(cb);
      setMinInterval(mi);
      setSkipUnknown(!!data.skip_unknown);
      setSkipCatchAll(!!data.skip_catch_all);
      setConnectionTested(data.connection_tested || false);
      setCredsChanged(false);
      savedStateRef.current = { provider: p, customUrl: cu, customField: cf, customValidValues: cvv, customInvalidValues: civ, customMethod: cm, customHeaders: headersKey(ch), customBody: cb, minInterval: mi, skipUnknown: !!data.skip_unknown, skipCatchAll: !!data.skip_catch_all };
    }).catch(() => {});
  }, []);

  // ── helpers ────────────────────────────────────────────────────────────────
  const parseValues = str => str.split(',').map(s => s.trim()).filter(Boolean);
  const headersObject = () => Object.fromEntries(
    customHeaders.filter(h => h.key.trim()).map(h => [h.key.trim(), h.value])
  );
  const bodyForRequest = () => (customMethod === 'POST' ? customBody : '');
  const minIntervalValue = () => {
    const n = Number(minInterval);
    return Number.isFinite(n) && n >= 0 ? Math.min(n, 3600) : undefined;
  };
  // {email} may live in the URL, or (for POST) in the request body
  const configError = () => {
    if (!customUrl.trim()) return 'Enter the API URL';
    if (customUrl.includes('{email}')) return null;
    if (customMethod === 'POST' && customBody.includes('{email}')) return null;
    return customMethod === 'POST'
      ? 'Put {email} in the URL or the request body'
      : 'URL must contain {email}';
  };
  const resetCustomResults = () => {
    setProbeResult(null);
    setCustomTestResults(null);
  };
  const updateHeader = (idx, field, value) => {
    setCustomHeaders(hs => hs.map((h, i) => (i === idx ? { ...h, [field]: value } : h)));
    resetCustomResults();
  };

  const save = async () => {
    setSaving(true);
    try {
      const payload = {
        enabled,
        provider,
        custom_url: customUrl,
        custom_field_path: customField,
        custom_valid_values: parseValues(customValidValues),
        custom_invalid_values: parseValues(customInvalidValues),
        custom_method: customMethod,
        custom_headers: headersObject(),
        custom_body: bodyForRequest(),
        min_interval_seconds: minIntervalValue(),
        skip_unknown: skipUnknown,
        skip_catch_all: skipCatchAll,
      };
      if (apiKey) payload.api_key = apiKey;
      const res = await api.post('/settings/email-verification', payload);
      setApiKey('');
      setApiKeyMasked(res.api_key_masked || '');
      savedStateRef.current = { provider, customUrl, customField, customValidValues, customInvalidValues, customMethod, customHeaders: headersKey(customHeaders), customBody, minInterval, skipUnknown, skipCatchAll };
      setCustomTestResults(null);
      // Any credential change resets tested state on the backend; mirror that locally
      if (credsChanged) {
        setConnectionTested(false);
        setTestResult(null);
      }
      setCredsChanged(false);
      notify({ type: 'success', message: 'Email verification settings saved' });
    } catch (e) {
      notify({ type: 'error', message: e.message });
    } finally {
      setSaving(false);
    }
  };

  const testApiKey = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const body = {};
      if (apiKey) body.api_key = apiKey;
      const res = await api.post('/settings/email-verification/test', body);
      setTestResult(res);
      if (res.ok) {
        setConnectionTested(true);
        setCredsChanged(false);
      }
    } catch (e) {
      setTestResult({ ok: false, error: e.message });
    } finally {
      setTesting(false);
    }
  };

  const probeUrl = async () => {
    const err = configError();
    if (err) return notify({ type: 'error', message: err });
    setProbing(true);
    setProbeResult(null);
    const emailToProbe = probeEmail.trim() || 'test@gmail.com';
    try {
      const res = await api.post('/settings/email-verification/test-custom', {
        url_template: customUrl,
        field_path: '',
        valid_values: [],
        invalid_values: [],
        method: customMethod,
        headers: headersObject(),
        body: bodyForRequest(),
        test_emails: [emailToProbe],
      });
      const first = res.results?.[0];
      setProbeResult(first ? { email: first.email, response: first.raw_response } : null);
    } catch (e) {
      notify({ type: 'error', message: e.message });
    } finally {
      setProbing(false);
    }
  };

  const runTest = async () => {
    const err = configError();
    if (err) return notify({ type: 'error', message: err });
    setCustomTesting(true);
    setCustomTestResults(null);
    const extra = extraEmails
      .split(/[\n,]+/)
      .map(s => s.trim())
      .filter(Boolean)
      .slice(0, MAX_TEST_EMAILS);
    try {
      const res = await api.post('/settings/email-verification/test-custom', {
        url_template: customUrl,
        field_path: customField,
        valid_values: parseValues(customValidValues),
        invalid_values: parseValues(customInvalidValues),
        method: customMethod,
        headers: headersObject(),
        body: bodyForRequest(),
        test_emails: extra, // empty = backend auto-picks from inboxes/leads/synthetics
      });
      setCustomTestResults(res.results || []);
      setConnectionTested(true);
      setCredsChanged(false);
      notify({ type: 'success', message: `Tested ${res.results?.length ?? 0} emails` });
    } catch (e) {
      notify({ type: 'error', message: e.message });
    } finally {
      setCustomTesting(false);
    }
  };

  // ── render ─────────────────────────────────────────────────────────────────
  return (
    <Card className="mb-4">

      {/* ── header row ── */}
      <div
        className="flex items-center justify-between cursor-pointer select-none"
        onClick={() => setExpanded(v => !v)}
      >
        <div className="flex items-center gap-3 min-w-0">
          <span className={`text-gray-400 transition-transform text-xs ${expanded ? 'rotate-90' : ''}`}>▶</span>
          <h3 className="text-sm font-semibold text-gray-800 dark:text-gray-100 truncate">Email Verification</h3>
          {enabled
            ? <span className="text-[10px] bg-green-100 text-green-700 border border-green-200 rounded-full px-2 py-0.5 font-medium shrink-0">Enabled</span>
            : <span className="text-[10px] bg-gray-100 text-gray-500 border rounded-full px-2 py-0.5 font-medium shrink-0">Disabled</span>
          }
        </div>
        <label className="flex items-center gap-1.5 cursor-pointer shrink-0 ml-4" onClick={e => e.stopPropagation()}>
          <input
            type="checkbox"
            checked={enabled}
            className="rounded"
            onChange={async e => {
              const next = e.target.checked;
              if (next && (!connectionTested || credsChanged)) {
                notify({ type: 'error', message: 'Run "Test Connection" successfully before enabling email verification.' });
                return;
              }
              setEnabled(next);
              try {
                await api.post('/settings/email-verification', {
                  enabled: next, provider,
                  custom_url: customUrl, custom_field_path: customField,
                  custom_valid_values: parseValues(customValidValues),
                  custom_invalid_values: parseValues(customInvalidValues),
                  custom_method: customMethod,
                  custom_headers: headersObject(),
                  custom_body: bodyForRequest(),
                  min_interval_seconds: minIntervalValue(),
                  ...(apiKey ? { api_key: apiKey } : {}),
                });
                notify({ type: 'success', message: `Email verification ${next ? 'enabled' : 'disabled'}` });
              } catch (err) { notify({ type: 'error', message: err.message }); }
            }}
          />
          <span className="text-xs font-medium text-gray-600 whitespace-nowrap">
            Enable
          </span>
        </label>
      </div>

      {/* ── expandable body ── */}
      <div className={`grid transition-[grid-template-rows] duration-200 ease-in-out ${expanded ? 'grid-rows-[1fr]' : 'grid-rows-[0fr]'}`}>
        <div className="min-h-0 overflow-hidden">
          <div className="mt-4 space-y-5 border-t pt-4">

            <p className="text-sm text-gray-500">
              Automatically check each lead's email address before sending. Addresses that look fake or
              undeliverable are skipped so you don't waste sending quota.
            </p>

            {/* ── Provider selector ── */}
            <div>
              <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                Verification service
              </label>
              <select
                className="border rounded-lg px-3 py-2 text-sm w-full max-w-xs dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300"
                value={provider}
                onChange={e => {
                  setProvider(e.target.value);
                  setCustomTestResults(null);
                  setProbeResult(null);
                  setConnectionTested(false);
                  setCredsChanged(true);
                  setTestResult(null);
                }}
              >
                {(providers.length > 0 ? providers : ['mailtester_ninja']).map(p => (
                  <option key={p} value={p}>
                    {p === 'custom'           ? 'My own API (custom)'
                      : p === 'mailtester_ninja' ? 'Mailtester Ninja'
                      : p.replace(/_/g, ' ')}
                  </option>
                ))}
              </select>
            </div>

            {/* ── API key (built-in providers) ── */}
            {provider !== 'custom' && (
              <div>
                <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">API Key</label>
                <input
                  type="password"
                  className="border rounded-lg px-3 py-2 text-sm w-full max-w-md dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300"
                  placeholder={apiKeyMasked || 'Enter API key'}
                  value={apiKey}
                  onChange={e => {
                    setApiKey(e.target.value);
                    if (e.target.value) {
                      setConnectionTested(false);
                      setCredsChanged(true);
                      setTestResult(null);
                    }
                  }}
                />
                {apiKeyMasked && !apiKey && (
                  <p className="text-xs text-gray-400 mt-1">Current key: {apiKeyMasked}</p>
                )}
              </div>
            )}

            {/* ══════════════════════════════════════════════
                Custom provider wizard
                ══════════════════════════════════════════════ */}
            {provider === 'custom' && (
              <div className="space-y-6 p-4 bg-gray-50 dark:bg-gray-800/50 rounded-xl border border-dashed border-gray-300 dark:border-gray-600">

                {/* ── Step 1: URL ── */}
                <div>
                  <StepLabel n={1} title="Enter your API's web address" />
                  <p className="text-xs text-gray-500 mb-2">
                    Include <code className="bg-gray-200 dark:bg-gray-700 px-1 rounded font-mono">{'{email}'}</code> where
                    the email should go (for POST you can put it in the request body instead). The system will
                    replace it automatically for each address checked.
                  </p>
                  <div className="flex gap-2 flex-wrap">
                    <input
                      type="text"
                      className="flex-1 min-w-0 border rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:border-gray-600 font-mono focus:outline-none focus:ring-2 focus:ring-teal-300"
                      placeholder="https://api.example.com/verify?email={email}"
                      value={customUrl}
                      onChange={e => {
                        setCustomUrl(e.target.value);
                        setProbeResult(null);
                        setCustomTestResults(null);
                      }}
                    />
                    <select
                      className="border rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300"
                      value={customMethod}
                      onChange={e => {
                        setCustomMethod(e.target.value);
                        resetCustomResults();
                      }}
                    >
                      <option value="GET">GET</option>
                      <option value="POST">POST</option>
                    </select>
                  </div>

                  {/* ── Headers ── */}
                  <div className="mt-3">
                    <p className="text-xs font-medium text-gray-600 dark:text-gray-300 mb-1">
                      Headers <span className="font-normal text-gray-400">(optional, e.g. an API key or Authorization header)</span>
                    </p>
                    {customHeaders.length > 0 && (
                      <div className="space-y-2">
                        {customHeaders.map((h, idx) => (
                          <div key={idx} className="grid grid-cols-[minmax(0,2fr)_minmax(0,3fr)_auto] gap-2 items-center">
                            <input
                              type="text"
                              className="min-w-0 border rounded-lg px-3 py-1.5 text-sm dark:bg-gray-800 dark:border-gray-600 font-mono focus:outline-none focus:ring-2 focus:ring-teal-300"
                              placeholder="Header name"
                              value={h.key}
                              onChange={e => updateHeader(idx, 'key', e.target.value)}
                            />
                            <input
                              type="text"
                              className="min-w-0 border rounded-lg px-3 py-1.5 text-sm dark:bg-gray-800 dark:border-gray-600 font-mono focus:outline-none focus:ring-2 focus:ring-teal-300"
                              placeholder="Value"
                              value={h.value}
                              onChange={e => updateHeader(idx, 'value', e.target.value)}
                            />
                            <button
                              type="button"
                              className="text-gray-400 hover:text-red-500 px-2 text-sm"
                              title="Remove header"
                              onClick={() => {
                                setCustomHeaders(hs => hs.filter((_, i) => i !== idx));
                                resetCustomResults();
                              }}
                            >
                              ✕
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                    <Button
                      size="sm"
                      variant="outline"
                      className="mt-2"
                      onClick={() => setCustomHeaders(hs => [...hs, { key: '', value: '' }])}
                    >
                      + Add header
                    </Button>
                  </div>

                  {/* ── Body (POST only) ── */}
                  {customMethod === 'POST' && (
                    <div className="mt-3">
                      <p className="text-xs font-medium text-gray-600 dark:text-gray-300 mb-1">
                        Request body <span className="font-normal text-gray-400">(optional)</span>
                      </p>
                      <p className="text-xs text-gray-500 mb-1">
                        Use <code className="bg-gray-200 dark:bg-gray-700 px-1 rounded font-mono">{'{email}'}</code> where
                        the email should go. JSON bodies are sent as <code className="font-mono">application/json</code> unless
                        you set a Content-Type header.
                      </p>
                      <textarea
                        className="border rounded-lg px-3 py-2 text-sm w-full dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300 resize-y font-mono"
                        rows={4}
                        placeholder={'{\n  "email": "{email}"\n}'}
                        value={customBody}
                        onChange={e => {
                          setCustomBody(e.target.value);
                          resetCustomResults();
                        }}
                      />
                    </div>
                  )}
                </div>

                {/* ── Step 2: Probe ── */}
                <div>
                  <StepLabel n={2} title="Preview the response" />
                  <p className="text-xs text-gray-500 mb-2">
                    Send one request to see what your API actually returns. Use any email address you like.
                  </p>
                  <div className="flex gap-2 flex-wrap items-center">
                    <input
                      type="email"
                      className="border rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300 w-56"
                      placeholder="test@gmail.com"
                      value={probeEmail}
                      onChange={e => setProbeEmail(e.target.value)}
                    />
                    <Button size="sm" variant="outline" onClick={probeUrl} disabled={probing || !!configError()}>
                      {probing ? 'Loading…' : 'Preview response'}
                    </Button>
                  </div>

                  {probeResult && (
                    <div className="mt-3 rounded-lg bg-gray-100 dark:bg-gray-900 border text-xs font-mono p-3 overflow-x-auto max-h-48">
                      <p className="text-gray-500 mb-1 font-sans font-medium not-italic">
                        Response for <strong>{probeResult.email}</strong>:
                      </p>
                      <pre className="whitespace-pre-wrap break-all text-gray-700 dark:text-gray-300">
                        {JSON.stringify(probeResult.response, null, 2)}
                      </pre>
                    </div>
                  )}
                </div>

                {/* ── Step 3: Field ── */}
                <div>
                  <StepLabel n={3} title="Which field shows the result?" />
                  <p className="text-xs text-gray-500 mb-2">
                    Look at the response above and type the name of the field that tells you if the email is good
                    or bad. If it's inside a nested object, use a dot — e.g.{' '}
                    <code className="bg-gray-200 dark:bg-gray-700 px-0.5 rounded font-mono">data.status</code>.
                  </p>
                  <input
                    type="text"
                    className="border rounded-lg px-3 py-2 text-sm w-full max-w-sm dark:bg-gray-800 dark:border-gray-600 font-mono focus:outline-none focus:ring-2 focus:ring-teal-300"
                    placeholder="status"
                    value={customField}
                    onChange={e => setCustomField(e.target.value)}
                  />
                </div>

                {/* ── Step 4: Good / Bad values ── */}
                <div>
                  <StepLabel n={4} title="What do the values mean?" />
                  <p className="text-xs text-gray-500 mb-3">
                    Type the exact values your API uses and separate them with a comma.
                    Anything not listed is treated as unknown — the email is still sent.
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label className="flex items-center gap-1.5 text-sm font-medium text-green-700 dark:text-green-400 mb-1">
                        <span>✓</span> Good — email is valid, send it
                      </label>
                      <input
                        type="text"
                        className="border rounded-lg px-3 py-2 text-sm w-full dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-green-300"
                        placeholder="valid, ok, deliverable"
                        value={customValidValues}
                        onChange={e => setCustomValidValues(e.target.value)}
                      />
                    </div>
                    <div>
                      <label className="flex items-center gap-1.5 text-sm font-medium text-red-600 dark:text-red-400 mb-1">
                        <span>✗</span> Bad — skip this email
                      </label>
                      <input
                        type="text"
                        className="border rounded-lg px-3 py-2 text-sm w-full dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-red-300"
                        placeholder="invalid, blocked, risky"
                        value={customInvalidValues}
                        onChange={e => setCustomInvalidValues(e.target.value)}
                      />
                    </div>
                  </div>
                  {(() => {
                    const bad = new Set(parseValues(customInvalidValues).map(v => v.toLowerCase()));
                    const both = [...new Set(parseValues(customValidValues).map(v => v.toLowerCase()))].filter(v => bad.has(v));
                    return both.length > 0 ? (
                      <p className="text-xs text-amber-600 mt-2">
                        ⚠ {both.map(v => `"${v}"`).join(', ')} {both.length === 1 ? 'is' : 'are'} in both lists and
                        will be treated as Bad (skipped). Remove {both.length === 1 ? 'it' : 'them'} from one list.
                      </p>
                    ) : null;
                  })()}
                </div>

                {/* ── Step 5: Run test ── */}
                <div>
                  <StepLabel n={5} title="Run a test before saving" />
                  <p className="text-xs text-gray-500 mb-2">
                    We'll automatically test a sample of your inboxes and leads. You can also add your own
                    addresses below (up to {MAX_TEST_EMAILS}), one per line or separated by commas.
                  </p>
                  <textarea
                    className="border rounded-lg px-3 py-2 text-sm w-full dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300 resize-none font-mono"
                    rows={3}
                    placeholder={`Optional — add up to ${MAX_TEST_EMAILS} emails\nexample@gmail.com\ntest@domain.com`}
                    value={extraEmails}
                    onChange={e => setExtraEmails(e.target.value)}
                  />
                  {(() => {
                    const n = extraEmails.split(/[\n,]+/).map(s => s.trim()).filter(Boolean).length;
                    return n > MAX_TEST_EMAILS
                      ? <p className="text-xs text-amber-600 mt-1">Only the first {MAX_TEST_EMAILS} will be tested.</p>
                      : null;
                  })()}
                  <div className="mt-2">
                    <Button size="sm" variant="outline" onClick={runTest} disabled={customTesting || !!configError()}>
                      {customTesting ? 'Testing…' : 'Run test'}
                    </Button>
                  </div>
                </div>

                {/* ── Test results ── */}
                {customTestResults !== null && (
                  <div>
                    <p className="text-sm font-medium text-gray-700 dark:text-gray-300 mb-2">
                      Results — check the "Decision" column matches what you'd expect:
                    </p>
                    <div className="overflow-x-auto rounded-lg border">
                      <table className="w-full text-xs">
                        <thead className="bg-gray-50 dark:bg-gray-800">
                          <tr>
                            <th className="px-3 py-2 text-left font-medium text-gray-500">Email address</th>
                            <th className="px-3 py-2 text-left font-medium text-gray-500">API returned</th>
                            <th className="px-3 py-2 text-left font-medium text-gray-500">Decision</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y">
                          {customTestResults.map((r, i) => {
                            const s = STATUS_ICON[r.status] || { icon: '', label: r.status, cls: 'text-gray-500' };
                            return (
                              <tr key={i} className="hover:bg-gray-50 dark:hover:bg-gray-800/40 align-top">
                                <td className="px-3 py-2 font-mono">{r.email}</td>
                                <td className="px-3 py-2 font-mono text-gray-600 dark:text-gray-400">
                                  <ReturnedValue result={r} fieldPath={customField} />
                                </td>
                                <td className={`px-3 py-2 ${s.cls}`}>
                                  {s.icon} {s.label}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                    {customTestResults.some(r => r.error) && (
                      <p className="text-xs text-red-600 mt-2">
                        ✗ Some requests failed, so those emails couldn't be checked. Click "response" on a row to see
                        what your API sent back (often a missing or wrong API key header, or a wrong URL).
                      </p>
                    )}
                    {customTestResults.some(r => !r.error && !r.field_found) && (
                      <p className="text-xs text-amber-600 mt-2">
                        ⚠ The field <code className="font-mono">{customField || '(empty)'}</code> wasn't found in some
                        responses. Click "response" to see the actual shape and fix step 3 (e.g.{' '}
                        <code className="font-mono">data.status</code> or <code className="font-mono">results.0.status</code>).
                      </p>
                    )}
                    {customTestResults.some(r => r.status === 'unknown' && !r.error && r.field_found) && (
                      <p className="text-xs text-amber-600 mt-2">
                        ⚠ Some emails came back as unknown — the value your API returned isn't in your Good or Bad
                        list. Add it above, or leave it to allow those emails through.
                      </p>
                    )}
                    <p className="text-xs text-gray-400 mt-1">
                      Happy with the results? Click Save below.
                    </p>
                  </div>
                )}

              </div>
            )}
            {/* ── end custom provider wizard ── */}

            {/* ── Rate limit (applies to every provider) ── */}
            <div>
              <label className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                Minimum seconds between checks
              </label>
              <div className="flex items-center gap-2">
                <div className="w-28">
                  <input
                    type="number"
                    min="0"
                    max="3600"
                    step="0.5"
                    className="border rounded-lg px-3 py-2 text-sm dark:bg-gray-800 dark:border-gray-600 focus:outline-none focus:ring-2 focus:ring-teal-300"
                    value={minInterval}
                    onChange={e => setMinInterval(e.target.value)}
                  />
                </div>
                <span className="text-xs text-gray-500">
                  The verification queue sends at most one request this often. Raise it if your
                  provider rate-limits you; 0 means no delay.
                </span>
              </div>
            </div>

            {/* ── Which results to skip when sending (applies to every provider) ── */}
            <div>
              <p className="block text-sm font-medium text-gray-700 dark:text-gray-300 mb-1">
                Don't send to
              </p>
              <p className="text-xs text-gray-500 mb-2">
                Invalid and risky addresses are always skipped. You can also skip addresses the
                provider couldn't confirm. Changing this rebuilds the sending queue.
              </p>
              <div className="space-y-1.5">
                <label className="flex items-start gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    className="rounded mt-0.5"
                    checked={skipUnknown}
                    onChange={e => setSkipUnknown(e.target.checked)}
                  />
                  <span className="text-sm text-gray-700 dark:text-gray-300">
                    Unknown
                    <span className="block text-xs text-gray-500">
                      The provider couldn't tell whether the mailbox exists.
                    </span>
                  </span>
                </label>
                <label className="flex items-start gap-2 cursor-pointer">
                  <input
                    type="checkbox"
                    className="rounded mt-0.5"
                    checked={skipCatchAll}
                    onChange={e => setSkipCatchAll(e.target.checked)}
                  />
                  <span className="text-sm text-gray-700 dark:text-gray-300">
                    Catch-all
                    <span className="block text-xs text-gray-500">
                      The domain accepts every address, so the mailbox can't be confirmed.
                    </span>
                  </span>
                </label>
              </div>
            </div>

            {/* ── Save / Test connection ── */}
            <div className="space-y-2">
              {savedStateRef.current != null && (
                provider !== savedStateRef.current.provider ||
                customUrl !== savedStateRef.current.customUrl ||
                customField !== savedStateRef.current.customField ||
                customValidValues !== savedStateRef.current.customValidValues ||
                customInvalidValues !== savedStateRef.current.customInvalidValues ||
                customMethod !== savedStateRef.current.customMethod ||
                headersKey(customHeaders) !== savedStateRef.current.customHeaders ||
                customBody !== savedStateRef.current.customBody ||
                minInterval !== savedStateRef.current.minInterval ||
                skipUnknown !== savedStateRef.current.skipUnknown ||
                skipCatchAll !== savedStateRef.current.skipCatchAll ||
                !!apiKey
              ) && (
                <p className="text-xs text-amber-600 font-medium">⚠ Unsaved changes — click Save to apply</p>
              )}
              <div className="flex items-center gap-3 flex-wrap">
                <Button size="sm" onClick={save} disabled={saving}>
                  {saving ? 'Saving…' : 'Save'}
                </Button>
                {provider !== 'custom' && (
                  <Button
                    size="sm"
                    className={(connectionTested && !credsChanged)
                      ? 'bg-green-600 text-white border-green-600 hover:bg-green-700'
                      : ''}
                    variant={(connectionTested && !credsChanged) ? undefined : 'outline'}
                    onClick={testApiKey}
                    disabled={testing}
                  >
                    {testing ? 'Testing…' : (connectionTested && !credsChanged) ? '✓ Connection Tested' : 'Test Connection'}
                  </Button>
                )}
                {(!connectionTested || credsChanged) && (
                  <span className="text-xs text-amber-600">Test connection before enabling</span>
                )}
              </div>
            </div>

            {testResult && (
              <div className={`text-sm p-3 rounded-lg ${testResult.ok
                ? 'bg-green-50 text-green-700 border border-green-200'
                : 'bg-red-50 text-red-700 border border-red-200'}`}
              >
                {testResult.ok
                  ? <>Connection successful — status: <strong>{testResult.status || 'ok'}</strong>{testResult.message ? ` (${testResult.message})` : ''}</>
                  : <>Test failed: {testResult.error}</>
                }
              </div>
            )}

          </div>
        </div>
      </div>
    </Card>
  );
}

/* ── small helpers ── */
// "API returned" cell for the run-test table: the mapped value, or why there isn't one
function ReturnedValue({ result, fieldPath }) {
  const [open, setOpen] = useState(false);
  let content;
  if (result.error) {
    content = <span className="text-red-600 font-sans">Request failed: {result.message}</span>;
  } else if (!result.field_found) {
    content = (
      <span className="text-amber-600 font-sans">
        Field <code className="font-mono">{fieldPath || '(empty)'}</code> not found
      </span>
    );
  } else if (result.raw_field_value === null || result.raw_field_value === undefined) {
    content = <span className="text-gray-400 italic">null</span>;
  } else {
    content = typeof result.raw_field_value === 'object'
      ? JSON.stringify(result.raw_field_value)
      : String(result.raw_field_value);
  }
  return (
    <div>
      {content}
      {result.raw_response && Object.keys(result.raw_response).length > 0 && (
        <button
          type="button"
          className="ml-2 text-[11px] text-teal-600 hover:underline font-sans"
          onClick={() => setOpen(v => !v)}
        >
          {open ? 'hide response' : 'response'}
        </button>
      )}
      {open && (
        <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-all rounded bg-gray-100 dark:bg-gray-900 p-2 text-[11px] text-gray-700 dark:text-gray-300">
          {JSON.stringify(result.raw_response, null, 2)}
        </pre>
      )}
    </div>
  );
}

// Stable string form of the header rows, for unsaved-change detection
function headersKey(rows) {
  return JSON.stringify(rows.filter(h => h.key.trim()).map(h => [h.key.trim(), h.value]));
}

function StepLabel({ n, title }) {
  return (
    <div className="flex items-center gap-2 mb-1">
      <span className="flex-shrink-0 w-5 h-5 rounded-full bg-teal-500 text-white text-[10px] font-bold flex items-center justify-center">
        {n}
      </span>
      <p className="text-sm font-semibold text-gray-700 dark:text-gray-200">{title}</p>
    </div>
  );
}
