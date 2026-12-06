import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { FORBIDDEN_EVENT, getCurrentUser, login as apiLogin, logout as apiLogout, UNAUTHORIZED_EVENT, type Role, type User } from './api';
import { AuthContext } from './useAuth';

const ROLE_RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

/** Loads the signed-in user, drops it when the API answers 401 and reloads it after a 403 (role changed). */
export const AuthProvider = ({ children }: { children: ReactNode }) => {
    const [user, setUser] = useState<User | null>(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        getCurrentUser()
            .then(setUser)
            .catch(() => setUser(null))
            .finally(() => setLoading(false));
        const signOut = () => setUser(null);
        const reload = () => getCurrentUser().then(setUser).catch(() => setUser(null));
        window.addEventListener(UNAUTHORIZED_EVENT, signOut);
        window.addEventListener(FORBIDDEN_EVENT, reload);
        return () => {
            window.removeEventListener(UNAUTHORIZED_EVENT, signOut);
            window.removeEventListener(FORBIDDEN_EVENT, reload);
        };
    }, []);

    const login = useCallback(async (email: string, password: string) => {
        setUser(await apiLogin(email, password));
    }, []);

    const logout = useCallback(async () => {
        try {
            await apiLogout();
        } finally {
            setUser(null);
        }
    }, []);

    const can = useCallback(
        (minimum: Role) => user !== null && ROLE_RANK[user.role] >= ROLE_RANK[minimum],
        [user],
    );

    return <AuthContext.Provider value={{ user, loading, login, logout, can }}>{children}</AuthContext.Provider>;
};
