import { Alert, Anchor, Button, Center, Group, PasswordInput, Stack, Text, TextInput, Title } from '@mantine/core';
import {
  IconAlertCircle,
  IconArrowRight,
  IconArrowsExchange,
  IconBeach,
  IconCake,
  IconCalendarCheck,
  IconCheck,
  IconClockPlus,
  IconFingerprint,
  IconHome,
  IconHourglass,
  IconLock,
  IconMail,
  IconReceipt2,
  IconShieldCheck,
  IconUserPlus,
} from '@tabler/icons-react';
import { useEffect, useMemo, useState } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { useAuth } from '../auth/AuthProvider';
import { errorMessage } from '../api/client';
import { toast } from '../lib/toast';
import { Brand } from '../components/Brand';
import { LanguageSwitch } from '../components/LanguageSwitch';
import { ORG_NAME } from '../brand.js';

/** A fixed, made-up morning used in the showcase: arrivals cluster just before a 10:00 start. */
function useSampleMorning() {
  return useMemo(() => {
    let seed = 7;
    const rnd = () => {
      seed = (seed * 16807) % 2147483647;
      return seed / 2147483647;
    };
    const bins = new Array(18).fill(0);
    for (let i = 0; i < 70; i++) {
      const g = (rnd() + rnd() + rnd()) / 3;
      bins[Math.min(17, Math.floor(g * 18))] += 1;
    }
    return bins;
  }, []);
}

function useNow() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  return now;
}

/** Counts up to `to` once, over about a second (shows the final number at once when movement is off). */
function useCountUp(to) {
  const [v, setV] = useState(0);
  useEffect(() => {
    const still = document.documentElement.dataset.motion === 'off' || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    if (still) {
      setV(to);
      return undefined;
    }
    let raf;
    const t0 = performance.now();
    const step = (t) => {
      const p = Math.min(1, (t - t0) / 1100);
      setV(Math.round(to * (1 - (1 - p) ** 3)));
      if (p < 1) raf = requestAnimationFrame(step);
    };
    const start = setTimeout(() => (raf = requestAnimationFrame(step)), 700);
    return () => {
      clearTimeout(start);
      cancelAnimationFrame(raf);
    };
  }, [to]);
  return v;
}

const WORDS = ['attendance', 'leave', 'payroll', 'people'];

function RotatingWord() {
  const [i, setI] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setI((x) => (x + 1) % WORDS.length), 2600);
    return () => clearInterval(id);
  }, []);
  return (
    <span className="hj-login-word" aria-live="off">
      <span key={WORDS[i]} className="hj-login-word-in">
        {WORDS[i]}
      </span>
    </span>
  );
}

const REQUESTS = [
  { kind: 'Leave', who: 'Sita Sharma', what: 'Annual leave · 2 days', icon: IconBeach },
  { kind: 'Work from home', who: 'Ram Thapa', what: 'Friday · from home', icon: IconHome },
  { kind: 'Missed punch fix', who: 'Anita Gurung', what: 'Clock-out 18:05 added', icon: IconFingerprint },
  { kind: 'Overtime', who: 'Bikash Rai', what: '2 h 30 m · Saturday', icon: IconClockPlus },
  { kind: 'Shift swap', who: 'Pooja KC', what: 'Morning ⇄ Evening', icon: IconArrowsExchange },
];

/** One request at a time: it arrives as "waiting", then turns "approved", then the next one comes in. */
function RequestFlow() {
  const [i, setI] = useState(0);
  const [done, setDone] = useState(false);
  useEffect(() => {
    const a = setTimeout(() => setDone(true), 1600);
    const b = setTimeout(() => {
      setDone(false);
      setI((x) => (x + 1) % REQUESTS.length);
    }, 3400);
    return () => {
      clearTimeout(a);
      clearTimeout(b);
    };
  }, [i]);
  const r = REQUESTS[i];
  const Ico = r.icon;
  return (
    <div key={i} className="hj-req">
      <div className="hj-gc-row" style={{ justifyContent: 'space-between' }}>
        <span className="hj-gc-label">{r.kind}</span>
        <span className={`hj-req-status${done ? ' ok' : ''}`}>
          {done ? <IconCheck size={13} stroke={3} /> : <IconHourglass size={13} stroke={2.4} />}
          {done ? 'Approved' : 'Waiting for approval'}
        </span>
      </div>
      <div className="hj-gc-row" style={{ marginTop: 10, gap: 10 }}>
        <span className="hj-req-icon">
          <Ico size={18} stroke={1.8} />
        </span>
        <div>
          <div className="hj-gc-mid" style={{ marginTop: 0 }}>{r.who}</div>
          <div className="hj-gc-sub" style={{ marginTop: 2 }}>{r.what}</div>
        </div>
      </div>
      <div className="hj-req-track">
        <span className={done ? 'full' : ''} />
      </div>
    </div>
  );
}

const EVENTS = [
  { icon: IconReceipt2, text: 'Payslip for Mangsir is ready', tone: 'a' },
  { icon: IconFingerprint, text: 'Hari clocked in at 09:52', tone: 'b' },
  { icon: IconBeach, text: "Sita's leave approved", tone: 'c' },
  { icon: IconHome, text: 'Work from home approved for Ram', tone: 'd' },
  { icon: IconCalendarCheck, text: 'Attendance fixed for 12 Mangsir', tone: 'b' },
  { icon: IconCake, text: 'Birthday today: Anita Gurung', tone: 'a' },
  { icon: IconClockPlus, text: 'Overtime 2 h 30 m approved', tone: 'c' },
  { icon: IconUserPlus, text: 'New joiner: Sujan Shrestha', tone: 'd' },
];

/** A live-looking feed: a new event slides in at the top every couple of seconds; the oldest one drops off. */
function ActivityFeed() {
  const [n, setN] = useState(3);
  useEffect(() => {
    const id = setInterval(() => setN((x) => x + 1), 2300);
    return () => clearInterval(id);
  }, []);
  const items = [0, 1, 2].map((k) => ({ id: n - k, ...EVENTS[(n - k) % EVENTS.length] }));
  return (
    <div>
      <div className="hj-gc-row" style={{ justifyContent: 'space-between', marginBottom: 10 }}>
        <span className="hj-gc-label">Live activity</span>
        <span className="hj-gc-dot hj-pulse" />
      </div>
      <div className="hj-feed">
        {items.map((e, k) => {
          const Ico = e.icon;
          return (
            <div key={e.id} className={`hj-feed-item${k === 0 ? ' new' : ''}`}>
              <span className={`hj-feed-icon t-${e.tone}`}>
                <Ico size={15} stroke={2} />
              </span>
              <span className="hj-feed-text">{e.text}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** The right half: the theme's gradient with a few live-looking cards from the app floating on it. */
function Showcase() {
  const now = useNow();
  const bins = useSampleMorning();
  const max = Math.max(...bins);
  const pay = useCountUp(68450);
  const time = now.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  const hour = now.getHours();
  return (
    <div className="hj-login-art" aria-hidden>
      <div className="hj-login-copy">
        <span className="hj-login-eyebrow">{ORG_NAME} · People ops</span>
        <h2 className="hj-login-headline">
          Everything about work,
          <br />
          from <RotatingWord />
          <br />
          in one place.
        </h2>
        <p className="hj-login-lead">Clock in, take time off, see your payslips and approve requests from any phone or computer.</p>
      </div>

      <div className="hj-login-stage">
        <div className="hj-glass-card hj-float-a" style={{ top: '2%', left: '0%', width: 240 }}>
          <div className="hj-gc-row">
            <span className="hj-gc-dot hj-pulse" />
            <span className="hj-gc-label">Clocked in</span>
          </div>
          <div className="hj-gc-big num">{time}</div>
          <div className="hj-gc-sub">{hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'} · Head Office</div>
        </div>

        <div className="hj-glass-card hj-float-b" style={{ top: '0%', right: '0%', width: 270 }}>
          <RequestFlow />
        </div>

        <div className="hj-glass-card hj-float-e hj-feed-card" style={{ top: '34%', left: '34%', width: 290 }}>
          <ActivityFeed />
        </div>

        <div className="hj-glass-card hj-float-c" style={{ bottom: '0%', left: '0%', width: 290 }}>
          <div className="hj-gc-row" style={{ justifyContent: 'space-between' }}>
            <span className="hj-gc-label">Arrivals this morning</span>
            <span className="hj-gc-chip">10:00 start</span>
          </div>
          <div className="hj-bars">
            {bins.map((n, i) => (
              <span key={i} style={{ height: `${Math.max(8, (n / max) * 100)}%`, animationDelay: `${300 + i * 45}ms` }} className={i > 12 ? 'late' : ''} />
            ))}
          </div>
        </div>

        <div className="hj-glass-card hj-float-d" style={{ bottom: '2%', right: '0%', width: 220 }}>
          <span className="hj-gc-label">Net pay · Mangsir</span>
          <div className="hj-gc-big num">Rs {pay.toLocaleString('en-IN')}</div>
          <div className="hj-gc-sub">Payslip ready · SSF and tax included</div>
        </div>
      </div>
    </div>
  );
}

export default function LoginPage() {
  const { user, login, completeTwoFactor, loading } = useAuth();
  const nav = useNavigate();
  const loc = useLocation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [challenge, setChallenge] = useState(null);
  const [code, setCode] = useState('');
  const [useRecovery, setUseRecovery] = useState(false);

  const next = (u) => (u.mustChangePassword ? '/change-password' : u.mustSetUpTwoFactor ? '/setup-two-step' : (loc.state?.from ?? '/'));
  if (!loading && user) return <Navigate to={next(user)} replace />;

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      if (challenge) {
        const r = await completeTwoFactor(challenge, code.trim());
        if (r.usedRecoveryCode)
          toast.info(
            'That recovery code is now used up. Make new ones under Profile, Sign-in security if you are running low.',
            'Signed in with a recovery code',
          );
        nav(next(r.user), { replace: true });
        return;
      }
      const r = await login(email.trim(), password);
      if ('twoFactorRequired' in r) {
        setChallenge(r.challenge);
        setCode('');
        return;
      }
      nav(next(r), { replace: true });
    } catch (err) {
      setError(errorMessage(err));
      // An expired or used-up challenge means starting again from the password.
      if (challenge && /expired/i.test(errorMessage(err))) {
        setChallenge(null);
        setPassword('');
      }
    } finally {
      setBusy(false);
    }
  };

  if (challenge) {
    return (
      <Center mih="100vh" p="md" bg="var(--hj-surface)">
        <Stack w="100%" maw={360} gap="xl" component="form" onSubmit={submit}>
          <Brand height={24} />
          <div>
            <Title order={1} fz={26} fw={700} style={{ letterSpacing: '-0.03em' }}>
              Two-step sign-in
            </Title>
            <Text c="dimmed" size="sm" mt={6}>
              {useRecovery
                ? 'Type one of the recovery codes you saved when you turned on two-step sign-in. Each code works once.'
                : 'Open your authenticator app and type the 6-digit code shown for Hajiri.'}
            </Text>
          </div>
          <Stack gap="md">
            {error ? (
              <Alert color="red" variant="light" icon={<IconAlertCircle size={18} />}>
                {error}
              </Alert>
            ) : null}
            {useRecovery ? (
              <TextInput
                label="Recovery code"
                placeholder="XXXX-XXXX-XXXX"
                value={code}
                onChange={(e) => setCode(e.currentTarget.value)}
                required
                autoFocus
                size="md"
                autoComplete="off"
                className="mono"
              />
            ) : (
              <TextInput
                label="Code"
                placeholder="123 456"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={7}
                value={code}
                onChange={(e) => setCode(e.currentTarget.value.replace(/[^\d ]/g, ''))}
                required
                autoFocus
                size="md"
                className="mono"
              />
            )}
            <Button type="submit" loading={busy} size="md" fullWidth rightSection={<IconArrowRight size={17} />}>
              Verify and sign in
            </Button>
            <Group justify="space-between">
              <Anchor
                component="button"
                type="button"
                size="sm"
                onClick={() => {
                  setUseRecovery(!useRecovery);
                  setCode('');
                  setError(null);
                }}
              >
                {useRecovery ? 'Use the authenticator app' : 'Lost your phone? Use a recovery code'}
              </Anchor>
              <Anchor
                component="button"
                type="button"
                size="sm"
                c="dimmed"
                onClick={() => {
                  setChallenge(null);
                  setPassword('');
                  setError(null);
                }}
              >
                Back
              </Anchor>
            </Group>
          </Stack>
          <Text size="xs" c="dimmed">
            No phone and no recovery codes? Ask an administrator to reset your two-step sign-in.
          </Text>
        </Stack>
      </Center>
    );
  }

  const hour = new Date().getHours();
  const hello = hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening';
  return (
    <div className="hj-login">
      <section className="hj-login-side">
        <Stack w="100%" maw={380} gap="xl" component="form" onSubmit={submit} className="hj-login-form">
          <Group justify="space-between" wrap="nowrap">
            <Brand height={26} />
            <LanguageSwitch />
          </Group>
          <div>
            <Text size="sm" fw={600} c="var(--hj-hydro)">
              {hello} 👋
            </Text>
            <Title order={1} fz={34} fw={750} mt={4} style={{ letterSpacing: '-0.035em' }}>
              Welcome back
            </Title>
            <Text c="dimmed" size="md" mt={6}>
              Sign in with your {ORG_NAME} work email.
            </Text>
          </div>
          <Stack gap="md">
            {error ? (
              <Alert color="red" variant="light" icon={<IconAlertCircle size={18} />}>
                {error}
              </Alert>
            ) : null}
            <TextInput
              label="Email"
              type="email"
              placeholder="you@example.com"
              autoComplete="username"
              value={email}
              onChange={(e) => setEmail(e.currentTarget.value)}
              required
              autoFocus
              size="lg"
              leftSection={<IconMail size={18} stroke={1.7} />}
            />
            <PasswordInput
              label="Password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.currentTarget.value)}
              required
              size="lg"
              leftSection={<IconLock size={18} stroke={1.7} />}
            />
            <Button type="submit" loading={busy} size="lg" fullWidth mt={6} rightSection={<IconArrowRight size={18} />} className="hj-login-go">
              Sign in
            </Button>
          </Stack>
          <Group gap={10} wrap="nowrap" className="hj-login-note">
            <IconShieldCheck size={20} stroke={1.7} color="var(--hj-hydro)" style={{ flex: "none" }} />
            <Text size="sm" c="dimmed">
              Protected by two-step sign-in when your company turns it on. Forgot your password? Ask People Ops to reset it.
            </Text>
          </Group>
        </Stack>
      </section>
      <Showcase />
    </div>
  );
}
