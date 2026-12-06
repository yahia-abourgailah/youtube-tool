import axios from 'axios';

const UNAUTHORIZED = 401;
const FORBIDDEN = 403;
export const UNAUTHORIZED_EVENT = 'auth:unauthorized';
export const FORBIDDEN_EVENT = 'auth:forbidden';

export type Role = 'viewer' | 'operator' | 'admin';

export interface User {
    id: number;
    email: string;
    role: Role;
    is_active: boolean;
    created_at: string | null;
    last_login_at: string | null;
}

export interface UserChanges {
    role?: Role;
    is_active?: boolean;
    password?: string;
}

const api = axios.create({
    baseURL: '/api',
});

api.interceptors.response.use(undefined, (error) => {
    const isLoginAttempt = error.config?.url === '/auth/login';
    if (error.response?.status === UNAUTHORIZED && !isLoginAttempt) {
        window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    }
    if (error.response?.status === FORBIDDEN) {
        window.dispatchEvent(new Event(FORBIDDEN_EVENT));
    }
    return Promise.reject(error);
});

/** The server's error message for a failed request, or a generic fallback. */
export const errorMessage = (error: unknown, fallback = 'Request failed'): string => {
    const detail = axios.isAxiosError(error) ? error.response?.data?.detail : undefined;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail) && detail[0]?.msg) return detail.map((d: { msg: string }) => d.msg).join('; ');
    return fallback;
};

export const chunkAudioUrl = (chunkId: string, duration: number) => `/api/chunks/${chunkId}/audio?d=${duration}`;

export const downloadFile = (path: string) => {
    window.location.assign(path);
};

export const login = (email: string, password: string) =>
    api.post<User>('/auth/login', { email, password }).then(res => res.data);
export const logout = () => api.post('/auth/logout');
export const getCurrentUser = () => api.get<User>('/auth/me').then(res => res.data);
export const changePassword = (current_password: string, new_password: string) =>
    api.post('/auth/password', { current_password, new_password });

export const getUsers = () => api.get<User[]>('/users/').then(res => res.data);
export const createUser = (email: string, password: string, role: Role) =>
    api.post<User>('/users/', { email, password, role }).then(res => res.data);
export const updateUser = (id: number, changes: UserChanges) =>
    api.patch<User>(`/users/${id}`, changes).then(res => res.data);

export const getStats = () => api.get('/stats').then(res => res.data);

export const getChannels = () => api.get('/channels/').then(res => res.data);
export const createChannel = (url: string) => api.post('/channels/', { url }).then(res => res.data);
export const uploadChannelsFile = (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post('/channels/upload', formData).then(res => res.data);
};
export const triggerChannelProcess = (id: number) => api.post(`/channels/${id}/process`).then(res => res.data);
export const stopChannelProcess = (id: number) => api.post(`/channels/${id}/stop`).then(res => res.data);
export const resetChannel = (id: number) => api.post(`/channels/${id}/reset`).then(res => res.data);
export const deleteChannel = (id: number) => api.delete(`/channels/${id}`).then(res => res.data);

export const getVideos = (params?: any) => api.get('/videos/', { params }).then(res => res.data);
export const retryVideo = (id: number, force = false) => api.post(`/videos/${id}/retry`, null, { params: { force } }).then(res => res.data);
export const retryAllVideos = () => api.post('/videos/retry-all').then(res => res.data);
export const retryFailedVideos = () => api.post('/videos/retry-failed').then(res => res.data);
export const cleanupStorage = () => api.post('/videos/cleanup').then(res => res.data);
export const deleteVideo = (id: number) => api.delete(`/videos/${id}`).then(res => res.data);
export const stopVideoTask = (id: number) => api.post(`/videos/${id}/stop`).then(res => res.data);
export const resetVideo = (id: number, force = false) => api.post(`/videos/${id}/reset`, null, { params: { force } }).then(res => res.data);
export const refineVideoVad = (id: number) => api.post(`/videos/${id}/refine-vad`).then(res => res.data);

export const getChunks = (params?: any) => api.get('/chunks/', { params }).then(res => res.data);
export const reprocessChunks = () => api.post('/chunks/reprocess-lengthy').then(res => res.data);
export const getChunkStats = () => api.get('/chunks/stats').then(res => res.data);
export const getChunkCounts = () => api.get('/chunks/counts').then(res => res.data);
export const updateChunkTranscript = (chunkId: string, transcript_text: string) => api.put(`/chunks/${chunkId}/transcript`, { transcript_text }).then(res => res.data);
export const deleteChunk = (chunkId: string) => api.delete(`/chunks/${chunkId}`).then(res => res.data);
export const trimChunk = (chunkId: string, trim_start: number, trim_end: number) =>
    api.put(`/chunks/${chunkId}/trim`, { trim_start, trim_end }).then(res => res.data);

export const getJobs = () => api.get('/jobs/').then(res => res.data);
export const getVideoLogs = (id: number) => api.get(`/videos/${id}/logs`).then(res => res.data);

export const getSettings = () => api.get('/settings/').then(res => res.data);
export const updateSettings = (data: any) => api.post('/settings/', data).then(res => res.data);

export const triggerExport = (data?: any) => api.post('/export/', data).then(res => res.data);

export const triggerTranscription = (data: any) => api.post('/transcribe/', data).then(res => res.data);
export const transcribeAllUntranscribed = () => api.post('/transcribe/all-untranscribed').then(res => res.data);

export const getQaReport = (params?: any) => api.get('/qa/report', { params }).then(res => res.data);
export const pruneLogs = (days = 90) => api.post('/logs/prune', null, { params: { days } }).then(res => res.data);

export default api;
