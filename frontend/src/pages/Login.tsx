import { useState, type FormEvent } from 'react';
import { LogIn } from 'lucide-react';
import { errorMessage } from '../api';
import { useAuth } from '../useAuth';

const Login = () => {
    const { login } = useAuth();
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [error, setError] = useState('');
    const [submitting, setSubmitting] = useState(false);

    const handleSubmit = async (event: FormEvent) => {
        event.preventDefault();
        setSubmitting(true);
        setError('');
        try {
            await login(email, password);
        } catch (err) {
            setError(errorMessage(err, 'Could not sign in'));
            setPassword('');
        } finally {
            setSubmitting(false);
        }
    };

    return (
        <div className="login-screen">
            <form className="card" onSubmit={handleSubmit} style={{ width: '100%', maxWidth: '380px', display: 'flex', flexDirection: 'column', gap: '1.25rem' }}>
                <h1 style={{ fontSize: '1.3rem', color: 'var(--accent-primary)' }}>YouTube Data Generator</h1>
                <div>
                    <label className="form-label" htmlFor="login-email">Email</label>
                    <input id="login-email" className="form-input" type="email" autoComplete="username" required autoFocus
                        value={email} onChange={(e) => setEmail(e.target.value)} />
                </div>
                <div>
                    <label className="form-label" htmlFor="login-password">Password</label>
                    <input id="login-password" className="form-input" type="password" autoComplete="current-password" required
                        value={password} onChange={(e) => setPassword(e.target.value)} />
                </div>
                {error && <p className="form-error" role="alert">{error}</p>}
                <button className="btn btn-primary" type="submit" disabled={submitting}>
                    <LogIn size={18} /> {submitting ? 'Signing in…' : 'Sign in'}
                </button>
            </form>
        </div>
    );
};

export default Login;
