import { createContext, useContext } from 'react';
import type { Role, User } from './api';

export interface AuthState {
    user: User | null;
    loading: boolean;
    login: (email: string, password: string) => Promise<void>;
    logout: () => Promise<void>;
    can: (minimum: Role) => boolean;
}

export const AuthContext = createContext<AuthState | null>(null);

/** The signed-in user and role check; use inside <AuthProvider>. */
export const useAuth = (): AuthState => {
    const auth = useContext(AuthContext);
    if (!auth) throw new Error('useAuth must be used inside <AuthProvider>');
    return auth;
};
