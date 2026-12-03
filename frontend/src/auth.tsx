import { useCallback, useEffect, useState, type ReactNode } from 'react';
import { getCurrentUser, login as apiLogin, logout as apiLogout, UNAUTHORIZED_EVENT, type Role, type User } from './api';
import { AuthContext } from './useAuth';

const ROLE_RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

/** Loads the signed-in user once and drops it whenever the API answers 401. */
export const AuthProvider = ({ children }: { children: ReactNode }) => {
    const [user, setUser] = useState<User | null>(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        getCurrentUser()
            .then(setUser)
            .catch(() => setUser(null))
            .finally(() => setLoading(false));
        const signOut = () => setUser(null);
        window.addEventListener(UNAUTHORIZED_EVENT, signOut);
        return () => window.removeEventListener(UNAUTHORIZED_EVENT, signOut);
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
