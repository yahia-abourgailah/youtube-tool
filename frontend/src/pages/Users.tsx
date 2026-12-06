import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { UserPlus, KeyRound } from 'lucide-react';
import { createUser, errorMessage, getUsers, updateUser, type Role, type User, type UserChanges } from '../api';
import { useAuth } from '../useAuth';

const ROLES: Role[] = ['viewer', 'operator', 'admin'];
const MIN_PASSWORD_LENGTH = 10;

const formatDate = (value: string | null) => (value ? new Date(value).toLocaleString() : 'Never');

const Users = () => {
    const { user: me } = useAuth();
    const [users, setUsers] = useState<User[]>([]);
    const [error, setError] = useState('');
    const [email, setEmail] = useState('');
    const [password, setPassword] = useState('');
    const [role, setRole] = useState<Role>('viewer');
    const [creating, setCreating] = useState(false);

    const load = useCallback(() => {
        getUsers().then(setUsers).catch((err) => setError(errorMessage(err, 'Could not load users')));
    }, []);

    useEffect(load, [load]);

    const handleCreate = async (event: FormEvent) => {
        event.preventDefault();
        setCreating(true);
        setError('');
        try {
            await createUser(email, password, role);
            setEmail('');
            setPassword('');
            setRole('viewer');
            load();
        } catch (err) {
            setError(errorMessage(err, 'Could not create the user'));
        } finally {
            setCreating(false);
        }
    };

    const applyChange = async (target: User, changes: UserChanges) => {
        setError('');
        try {
            const updated = await updateUser(target.id, changes);
            setUsers((current) => current.map((u) => (u.id === updated.id ? updated : u)));
        } catch (err) {
            setError(errorMessage(err, 'Could not update the user'));
        }
    };

    const handleResetPassword = (target: User) => {
        const newPassword = window.prompt(`New password for ${target.email} (at least ${MIN_PASSWORD_LENGTH} characters):`);
        if (newPassword) applyChange(target, { password: newPassword });
    };

    const handleActiveToggle = (target: User) => {
        const deactivating = target.is_active;
        if (deactivating && !window.confirm(`Deactivate ${target.email}? They are signed out immediately.`)) return;
        applyChange(target, { is_active: !deactivating });
    };

    return (
        <div>
            <h2 style={{ marginBottom: '2rem' }}>Users</h2>

            <div className="card" style={{ marginBottom: '1.5rem' }}>
                <h3 style={{ marginBottom: '1rem' }}>Add user</h3>
                <form onSubmit={handleCreate} style={{ display: 'flex', flexWrap: 'wrap', gap: '0.75rem', alignItems: 'flex-end' }}>
                    <div style={{ flex: '2 1 220px' }}>
                        <label className="form-label" htmlFor="new-user-email">Email</label>
                        <input id="new-user-email" className="form-input" type="email" required value={email} onChange={(e) => setEmail(e.target.value)} />
                    </div>
                    <div style={{ flex: '2 1 200px' }}>
                        <label className="form-label" htmlFor="new-user-password">Initial password</label>
                        <input id="new-user-password" className="form-input" type="password" autoComplete="new-password" required minLength={MIN_PASSWORD_LENGTH}
                            value={password} onChange={(e) => setPassword(e.target.value)} />
                    </div>
                    <div style={{ flex: '1 1 130px' }}>
                        <label className="form-label" htmlFor="new-user-role">Role</label>
                        <select id="new-user-role" className="form-input" value={role} onChange={(e) => setRole(e.target.value as Role)}>
                            {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                        </select>
                    </div>
                    <button className="btn btn-primary" type="submit" disabled={creating}><UserPlus size={18} /> Add</button>
                </form>
            </div>

            {error && <p className="form-error" role="alert" style={{ marginBottom: '1rem' }}>{error}</p>}

            <div className="card" style={{ overflowX: 'auto' }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left' }}>
                    <thead>
                        <tr style={{ color: 'var(--text-secondary)', borderBottom: '1px solid var(--border)' }}>
                            <th style={{ padding: '0.75rem 0.5rem' }}>Email</th>
                            <th style={{ padding: '0.75rem 0.5rem' }}>Role</th>
                            <th style={{ padding: '0.75rem 0.5rem' }}>Status</th>
                            <th style={{ padding: '0.75rem 0.5rem' }}>Last sign-in</th>
                            <th style={{ padding: '0.75rem 0.5rem' }}>Actions</th>
                        </tr>
                    </thead>
                    <tbody>
                        {users.map((u) => (
                            <tr key={u.id} style={{ borderBottom: '1px solid var(--border)', opacity: u.is_active ? 1 : 0.55 }}>
                                <td style={{ padding: '0.75rem 0.5rem' }}>{u.email}{u.id === me?.id && ' (you)'}</td>
                                <td style={{ padding: '0.75rem 0.5rem' }}>
                                    <select className="form-input" aria-label={`Role of ${u.email}`} value={u.role}
                                        onChange={(e) => applyChange(u, { role: e.target.value as Role })} style={{ width: 'auto' }}>
                                        {ROLES.map((r) => <option key={r} value={r}>{r}</option>)}
                                    </select>
                                </td>
                                <td style={{ padding: '0.75rem 0.5rem' }}>{u.is_active ? 'Active' : 'Deactivated'}</td>
                                <td style={{ padding: '0.75rem 0.5rem', color: 'var(--text-secondary)' }}>{formatDate(u.last_login_at)}</td>
                                <td style={{ padding: '0.75rem 0.5rem', display: 'flex', gap: '0.5rem' }}>
                                    <button className="btn" onClick={() => handleResetPassword(u)} title="Set a new password">
                                        <KeyRound size={16} /> Reset password
                                    </button>
                                    <button className="btn" onClick={() => handleActiveToggle(u)}>
                                        {u.is_active ? 'Deactivate' : 'Activate'}
                                    </button>
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    );
};

export default Users;
