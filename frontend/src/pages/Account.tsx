import { useState, type FormEvent } from 'react';
import { KeyRound } from 'lucide-react';
import { changePassword, errorMessage } from '../api';
import { useAuth } from '../useAuth';

const MIN_PASSWORD_LENGTH = 10;

const Account = () => {
    const { user } = useAuth();
    const [current, setCurrent] = useState('');
    const [next, setNext] = useState('');
    const [repeat, setRepeat] = useState('');
    const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null);
    const [saving, setSaving] = useState(false);

    const handleSubmit = async (event: FormEvent) => {
        event.preventDefault();
        if (next !== repeat) {
            setMessage({ text: 'The new passwords do not match', ok: false });
            return;
        }
        setSaving(true);
        try {
            await changePassword(current, next);
            setMessage({ text: 'Password changed. Other devices have been signed out.', ok: true });
            setCurrent('');
            setNext('');
            setRepeat('');
        } catch (err) {
            setMessage({ text: errorMessage(err, 'Could not change the password'), ok: false });
        } finally {
            setSaving(false);
        }
    };

    return (
        <div>
            <h2 style={{ marginBottom: '2rem' }}>Account</h2>
            <div className="card" style={{ maxWidth: '480px' }}>
                <p style={{ marginBottom: '1.5rem', color: 'var(--text-secondary)' }}>
                    {user?.email} · {user?.role}
                </p>
                <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
                    <div>
                        <label className="form-label" htmlFor="current-password">Current password</label>
                        <input id="current-password" className="form-input" type="password" autoComplete="current-password" required
                            value={current} onChange={(e) => setCurrent(e.target.value)} />
                    </div>
                    <div>
                        <label className="form-label" htmlFor="new-password">New password (at least {MIN_PASSWORD_LENGTH} characters)</label>
                        <input id="new-password" className="form-input" type="password" autoComplete="new-password" required minLength={MIN_PASSWORD_LENGTH}
                            value={next} onChange={(e) => setNext(e.target.value)} />
                    </div>
                    <div>
                        <label className="form-label" htmlFor="repeat-password">Repeat new password</label>
                        <input id="repeat-password" className="form-input" type="password" autoComplete="new-password" required minLength={MIN_PASSWORD_LENGTH}
                            value={repeat} onChange={(e) => setRepeat(e.target.value)} />
                    </div>
                    {message && <p className={message.ok ? '' : 'form-error'} role="status" style={message.ok ? { color: 'var(--success)' } : undefined}>{message.text}</p>}
                    <button className="btn btn-primary" type="submit" disabled={saving} style={{ width: 'fit-content' }}>
                        <KeyRound size={18} /> {saving ? 'Saving…' : 'Change password'}
                    </button>
                </form>
            </div>
        </div>
    );
};

export default Account;
