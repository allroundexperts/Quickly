import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../../api';
import { Button } from '../../components/ui/Button';
import { Alert } from './shared';

const SPECIAL_KEYS = new Set([
  'Enter', 'Backspace', 'Tab', 'Escape', 'Delete',
  'ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight', 'Home', 'End',
]);

/**
 * Live view of the account's own browser, running in the LinkedIn worker through the
 * account's proxy. The user signs in and passes any 2FA here; only cookies are kept.
 */
export default function LinkedInLiveLogin() {
  const { id } = useParams();
  const navigate = useNavigate();
  const canvasRef = useRef(null);
  const wsRef = useRef(null);
  const viewportRef = useRef({ width: 1366, height: 768 });
  const lastMoveRef = useRef(0);
  const [name, setName] = useState('');
  const [status, setStatus] = useState('Starting the login browser…');
  const [error, setError] = useState(null);
  const [done, setDone] = useState(false);

  useEffect(() => {
    let ws;
    let finished = false;
    let cancelled = false;
    const img = new Image();

    (async () => {
      try {
        const account = await api.get(`/linkedin/accounts/${id}`);
        setName(account.name);
        const { ws_path } = await api.post(`/linkedin/accounts/${id}/live-login`, {});
        if (cancelled) return;
        const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws';
        ws = new WebSocket(`${scheme}://${window.location.host}${ws_path}`);
        wsRef.current = ws;
      } catch (e) {
        setError(e.message);
        return;
      }

      ws.onmessage = (event) => {
        const msg = JSON.parse(event.data);
        const canvas = canvasRef.current;
        if (msg.t === 'viewport') {
          viewportRef.current = { width: msg.width, height: msg.height };
          if (canvas) {
            canvas.width = msg.width;
            canvas.height = msg.height;
          }
        } else if (msg.t === 'frame') {
          img.onload = () => canvas?.getContext('2d')?.drawImage(img, 0, 0, canvas.width, canvas.height);
          img.src = `data:image/jpeg;base64,${msg.data}`;
        } else if (msg.t === 'status') {
          setStatus(msg.message);
        } else if (msg.t === 'error') {
          finished = true;
          setError(msg.message);
        } else if (msg.t === 'done') {
          finished = true;
          setDone(true);
          setTimeout(() => navigate(`/linkedin/accounts/${id}`), 1500);
        }
      };
      ws.onclose = () => {
        if (!finished) setError((e) => e || 'The login browser disconnected. Reload the page to try again.');
      };
      ws.onerror = () => setError('Couldn’t connect to the LinkedIn worker. Check that the linkedin-worker container is running.');
    })();

    return () => {
      cancelled = true;
      ws?.close();
    };
  }, [id, navigate]);

  function send(msg) {
    if (wsRef.current?.readyState === WebSocket.OPEN) wsRef.current.send(JSON.stringify(msg));
  }

  function point(e) {
    const rect = e.currentTarget.getBoundingClientRect();
    const { width, height } = viewportRef.current;
    return {
      x: Math.round(((e.clientX - rect.left) / rect.width) * width),
      y: Math.round(((e.clientY - rect.top) / rect.height) * height),
    };
  }
  const buttonName = (b) => (b === 2 ? 'right' : b === 1 ? 'middle' : 'left');

  return (
    <div className="p-8 space-y-4">
      <div className="flex items-start justify-between">
        <div>
          <Link to={`/linkedin/accounts/${id}`} className="text-sm text-gray-500 hover:text-gray-800">Back to account</Link>
          <h1 className="text-2xl font-semibold">Sign in{name ? `: ${name}` : ''}</h1>
          <p className="mt-1 max-w-3xl text-sm text-gray-600">
            This is a live view of the account's own browser, running through its proxy. Click and type in it as
            normal. Only the session cookies are saved, never the password.
          </p>
        </div>
      </div>
      {done ? (
        <Alert tone="success">Signed in. The session is saved and the account is active.</Alert>
      ) : (
        <>
          {error ? <Alert tone="error">{error}</Alert> : <Alert>{status}</Alert>}
          <div className="flex items-center gap-3">
            <Button variant="secondary" size="sm" onClick={() => send({ t: 'reload' })}>Reload page</Button>
            <span className="text-xs text-gray-500">Click inside the view before typing. Paste works with Ctrl+V or Cmd+V.</span>
          </div>
          <canvas
            ref={canvasRef}
            width={1366}
            height={768}
            tabIndex={0}
            className="w-full max-w-5xl rounded-md border border-gray-300 bg-white outline-none focus:ring-2 focus:ring-primary/40"
            onContextMenu={(e) => e.preventDefault()}
            onMouseMove={(e) => {
              const now = Date.now();
              if (now - lastMoveRef.current < 40) return;
              lastMoveRef.current = now;
              send({ t: 'move', ...point(e) });
            }}
            onMouseDown={(e) => {
              e.currentTarget.focus();
              send({ t: 'down', button: buttonName(e.button), ...point(e) });
            }}
            onMouseUp={(e) => send({ t: 'up', button: buttonName(e.button), ...point(e) })}
            onWheel={(e) => send({ t: 'wheel', dx: e.deltaX, dy: e.deltaY })}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'v') return; // onPaste handles it
              if (SPECIAL_KEYS.has(e.key)) {
                e.preventDefault();
                send({ t: 'key', key: e.key });
              } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey) {
                e.preventDefault();
                send({ t: 'text', text: e.key });
              }
            }}
            onPaste={(e) => {
              e.preventDefault();
              send({ t: 'text', text: e.clipboardData.getData('text') });
            }}
          />
        </>
      )}
    </div>
  );
}
