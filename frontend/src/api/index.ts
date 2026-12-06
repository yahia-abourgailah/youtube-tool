import axios from 'axios';

const API_BASE = '/api/v1';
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

export interface Channel {
    id: number;
    url: string;
    name: string | null;
    speaker: string | null;
    status: string;
    created_at: string;
}

export interface Video {
    id: number;
    video_id: string;
    channel_id: number;
    title: string | null;
    duration: number | null;
    upload_date: string | null;
    status: string;
    retry_count: number;
    error_message: string | null;
    created_at: string;
    updated_at: string | null;
    channel: Channel | null;
}

export interface AudioChunk {
    id: number;
    chunk_id: string;
    video_id: number;
    file_path: string;
    duration: number;
    start_time: number;
    end_time: number;
    transcript_text: string;
    asr_model: string | null;
    asr_version: string | null;
    confidence: number | null;
    language: string | null;
    created_at: string;
}

export interface Job {
    id: number;
    job_type: string;
    entity_id: string;
    celery_task_id: string | null;
    status: string;
    progress: number;
    error_log_path: string | null;
    created_at: string;
    updated_at: string | null;
}

export interface ActivityLog {
    id: number;
    video_id: number | null;
    channel_id: number | null;
    user_id: number | null;
    message: string;
    level: string;
    created_at: string;
}

export interface Page<Item> {
    items: Item[];
    total: number;
    page: number;
    size: number;
    pages: number;
}

export interface VideoQuery {
    channel_id?: number;
    status?: string;
    search?: string;
    page?: number;
    size?: number;
    sort_by?: string;
    sort_order?: 'asc' | 'desc';
}

export interface ChunkQuery {
    video_id?: number;
    search?: string;
    transcribed?: boolean;
    page?: number;
    size?: number;
}

export interface Stats {
    total_videos: number;
    processed_videos: number;
    failed_videos: number;
    total_chunks: number;
    total_duration_hours: number;
}

export interface ChunkStats {
    count: number;
    avg_duration: number;
    p90_duration: number;
    p95_duration: number;
    min_duration: number;
    max_duration: number;
    total_duration: number;
}

export interface ChunkCounts {
    all: number;
    transcribed: number;
    untranscribed: number;
}

export interface Settings {
    sample_rate: number;
    silence_thresh: number;
    min_silence_len: number;
    min_chunk_len: number;
    max_chunk_len: number;
    retry_count: number;
    vad_threshold: number;
    min_speech_duration_ms: number;
    auto_transcribe: boolean;
    auto_retry: boolean;
}

export interface ExportRequest {
    repo_id?: string | null;
    hf_token?: string | null;
    private?: boolean;
    channel_ids?: number[] | null;
    channel_names?: Record<string, string> | null;
    split?: boolean;
    val_ratio?: number;
    test_ratio?: number;
}

export interface TranscribeRequest {
    channel_ids?: number[];
    video_ids?: number[];
    force_retranscribe?: boolean;
}

export interface QaQuery {
    min_chars?: number;
    min_chars_per_second?: number;
    max_chars_per_second?: number;
    sample_limit?: number;
}

export interface QaSample {
    chunk_id: string;
    video_id: number;
    duration: number | null;
    transcript: string;
    asr_model: string | null;
    language: string | null;
}

export interface QaReport {
    generated_at: string;
    parameters: Required<QaQuery>;
    summary: {
        total_chunks: number;
        transcribed_chunks: number;
        untranscribed_chunks: number;
        missing_audio_chunks: number;
        total_duration_hours: number;
        duplicate_transcripts: number;
    };
    issue_counts: Record<string, number>;
    issue_labels: Record<string, string>;
    issues: Record<string, QaSample[]>;
    duplicates: { transcript: string; count: number }[];
}

export interface Message {
    message: string;
}

export interface TaskStarted extends Message {
    task_id: string | null;
    job_id?: number;
}

export interface JobStarted extends Message {
    job_id: number;
}

export interface TasksStarted extends Message {
    task_ids: string[];
}

const api = axios.create({
    baseURL: API_BASE,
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

/** The server's error message, or the error's own message when the server sent none. */
export const errorDetail = (error: unknown): string =>
    errorMessage(error, error instanceof Error ? error.message : 'Request failed');

export const chunkAudioUrl = (chunkId: string, duration: number) => `${API_BASE}/chunks/${chunkId}/audio?d=${duration}`;

export const downloadFile = (path: string) => {
    window.location.assign(`${API_BASE}${path}`);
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

const data = <T>(response: { data: T }): T => response.data;

export const getStats = () => api.get<Stats>('/stats').then(data);

export const getChannels = () => api.get<Channel[]>('/channels/').then(data);
export const createChannel = (url: string) => api.post<Channel>('/channels/', { url }).then(data);
export const uploadChannelsFile = (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post<Channel[]>('/channels/upload', formData).then(data);
};
export const triggerChannelProcess = (id: number) => api.post<TaskStarted>(`/channels/${id}/process`).then(data);
export const stopChannelProcess = (id: number) => api.post<Message>(`/channels/${id}/stop`).then(data);
export const resetChannel = (id: number) => api.post<Message>(`/channels/${id}/reset`).then(data);
export const deleteChannel = (id: number) => api.delete<Message>(`/channels/${id}`).then(data);

export const getVideos = (params?: VideoQuery) => api.get<Page<Video>>('/videos/', { params }).then(data);
export const retryVideo = (id: number, force = false) =>
    api.post<TaskStarted>(`/videos/${id}/retry`, null, { params: { force } }).then(data);
export const retryAllVideos = () => api.post<Message>('/videos/retry-all').then(data);
export const retryFailedVideos = () => api.post<Message>('/videos/retry-failed').then(data);
export const cleanupStorage = () => api.post<Message>('/videos/cleanup').then(data);
export const deleteVideo = (id: number) => api.delete<Message>(`/videos/${id}`).then(data);
export const stopVideoTask = (id: number) => api.post<Message>(`/videos/${id}/stop`).then(data);
export const resetVideo = (id: number, force = false) =>
    api.post<Message>(`/videos/${id}/reset`, null, { params: { force } }).then(data);
export const refineVideoVad = (id: number) => api.post<TaskStarted>(`/videos/${id}/refine-vad`).then(data);
export const getVideoLogs = (id: number) => api.get<ActivityLog[]>(`/videos/${id}/logs`).then(data);

export const getChunks = (params?: ChunkQuery) => api.get<Page<AudioChunk>>('/chunks/', { params }).then(data);
export const reprocessChunks = () => api.post<JobStarted>('/chunks/reprocess-lengthy').then(data);
export const getChunkStats = () => api.get<ChunkStats>('/chunks/stats').then(data);
export const getChunkCounts = () => api.get<ChunkCounts>('/chunks/counts').then(data);
export const updateChunkTranscript = (chunkId: string, transcript_text: string) =>
    api.put<AudioChunk>(`/chunks/${chunkId}/transcript`, { transcript_text }).then(data);
export const deleteChunk = (chunkId: string) => api.delete<Message>(`/chunks/${chunkId}`).then(data);
export const trimChunk = (chunkId: string, trim_start: number, trim_end: number) =>
    api.put<AudioChunk>(`/chunks/${chunkId}/trim`, { trim_start, trim_end }).then(data);

export const getJobs = () => api.get<Job[]>('/jobs/').then(data);

export const getSettings = () => api.get<Settings>('/settings/').then(data);
export const updateSettings = (settings: Settings) => api.post<Settings>('/settings/', settings).then(data);

export const triggerExport = (request?: ExportRequest) => api.post<JobStarted>('/export/', request).then(data);

export const triggerTranscription = (request: TranscribeRequest) =>
    api.post<TasksStarted>('/transcribe/', request).then(data);
export const transcribeAllUntranscribed = () => api.post<TasksStarted>('/transcribe/all-untranscribed').then(data);

export const getQaReport = (params?: QaQuery) => api.get<QaReport>('/qa/report', { params }).then(data);
export const pruneLogs = (days = 90) => api.post<TaskStarted>('/logs/prune', null, { params: { days } }).then(data);

export default api;
