import React, { useEffect, useState } from 'react';
import { Plus, Upload, Play, Square, RotateCcw, Trash2 } from 'lucide-react';
import { getChannels, createChannel, uploadChannelsFile, triggerChannelProcess, stopChannelProcess, resetChannel, deleteChannel, errorDetail, type Channel } from '../api';
import { useAuth } from '../useAuth';

const Channels = () => {
    const { can } = useAuth();
    const [channels, setChannels] = useState<Channel[]>([]);
    const [url, setUrl] = useState('');
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        loadChannels();
    }, []);

    const loadChannels = () => {
        getChannels().then(setChannels).finally(() => setLoading(false));
    };

    const handleAddChannel = async (e: React.FormEvent) => {
        e.preventDefault();
        if (!url) return;

        let targetUrl = url;
        if (!targetUrl.startsWith('http://') && !targetUrl.startsWith('https://')) {
            targetUrl = 'https://' + targetUrl;
        }

        try {
            await createChannel(targetUrl);
            setUrl('');
            loadChannels();
        } catch (err) {
            console.error(err);
            alert(`Failed to add channel: ${errorDetail(err)}`);
        }
    };

    const handleFileUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
        if (e.target.files && e.target.files[0]) {
            try {
                await uploadChannelsFile(e.target.files[0]);
                loadChannels();
            } catch (err) {
                console.error(err);
                alert(`Failed to upload file: ${errorDetail(err)}`);
            }
        }
    };
    const handleStop = async (id: number) => {
        try {
            await stopChannelProcess(id);
            loadChannels();
        } catch (err) {
            console.error(err);
            alert(`Failed to stop process: ${errorDetail(err)}`);
        }
    };

    const handleReset = async (id: number) => {
        try {
            if (confirm('Are you sure you want to reset this channel? It will mark status as pending.')) {
                await resetChannel(id);
                loadChannels();
            }
        } catch (err) {
            console.error(err);
            alert(`Failed to reset channel: ${errorDetail(err)}`);
        }
    };

    const handleProcess = async (id: number) => {
        try {
            await triggerChannelProcess(id);
            loadChannels();
        } catch (err) {
            console.error(err);
            alert(`Failed to trigger process: ${errorDetail(err)}`);
        }
    };

    const handleDelete = async (id: number, name: string) => {
        if (!confirm(`Delete channel "${name}" and ALL of its videos, chunks and transcripts? This cannot be undone.`)) return;
        try {
            await deleteChannel(id);
            loadChannels();
        } catch (err) {
            alert(`Failed to delete channel: ${errorDetail(err)}`);
        }
    };

    return (
        <div>
            <h2 style={{ marginBottom: '2rem' }}>Channel Management</h2>

            {can('operator') && <div className="stats-grid">
                <div className="card">
                    <h3 style={{ marginBottom: '1rem' }}>Add Single Channel</h3>
                    <form onSubmit={handleAddChannel} style={{ display: 'flex', gap: '0.5rem' }}>
                        <input
                            type="text"
                            placeholder="YouTube Channel URL"
                            value={url}
                            onChange={(e) => setUrl(e.target.value)}
                            style={{ flex: 1, padding: '0.5rem', borderRadius: 'var(--radius-md)', border: '1px solid var(--border)', background: 'var(--bg-accent)', color: 'white' }}
                        />
                        <button className="btn btn-primary" type="submit"><Plus size={18} /> Add</button>
                    </form>
                </div>

                <div className="card">
                    <h3 style={{ marginBottom: '1rem' }}>Bulk Import (.txt)</h3>
                    <label className="btn btn-primary" style={{ cursor: 'pointer' }}>
                        <Upload size={18} /> Upload File
                        <input type="file" accept=".txt" hidden onChange={handleFileUpload} />
                    </label>
                </div>
            </div>}

            <div className="card">
                <h3 style={{ marginBottom: '1rem' }}>Monitored Channels</h3>
                {loading ? <p>Loading channels...</p> : (
                    <table style={{ width: '100%', borderCollapse: 'collapse' }}>
                        <thead>
                            <tr style={{ textAlign: 'left', borderBottom: '1px solid var(--border)' }}>
                                <th style={{ padding: '1rem 0' }}>Name/URL</th>
                                <th>Status</th>
                                <th>Actions</th>
                            </tr>
                        </thead>
                        <tbody>
                            {channels.map((channel: Channel) => (
                                <tr key={channel.id} style={{ borderBottom: '1px solid var(--border)' }}>
                                    <td style={{ padding: '1rem 0' }}>{channel.name || channel.url}</td>
                                    <td>
                                        <span style={{
                                            padding: '0.2rem 0.6rem',
                                            borderRadius: 'var(--radius-sm)',
                                            backgroundColor: channel.status === 'completed' ? 'var(--success)' : 'var(--bg-accent)',
                                            fontSize: '0.8rem'
                                        }}>{channel.status}</span>
                                    </td>
                                    <td>
                                        <div style={{ display: 'flex', gap: '0.5rem' }}>
                                            {!can('operator') ? null : channel.status === 'processing' ? (
                                                <button
                                                    className="btn btn-danger"
                                                    style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem', backgroundColor: 'var(--danger)' }}
                                                    onClick={() => handleStop(channel.id)}
                                                >
                                                    <Square size={14} /> Stop
                                                </button>
                                            ) : (
                                                <button
                                                    className="btn btn-primary"
                                                    style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                                                    onClick={() => handleProcess(channel.id)}
                                                    disabled={channel.status === 'processing'}
                                                >
                                                    <Play size={14} /> Process
                                                </button>
                                            )}

                                            {can('operator') && (channel.status === 'completed' || channel.status === 'failed') && (
                                                <button
                                                    className="btn"
                                                    style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }}
                                                    onClick={() => handleReset(channel.id)}
                                                >
                                                    <RotateCcw size={14} /> Reset
                                                </button>
                                            )}

                                            <button className="btn" style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem' }} onClick={() => { }}>View Videos</button>

                                            {can('admin') && <button
                                                className="btn"
                                                style={{ fontSize: '0.8rem', padding: '0.3rem 0.6rem', color: 'var(--danger)' }}
                                                onClick={() => handleDelete(channel.id, channel.name || channel.url)}
                                                title="Delete channel"
                                            >
                                                <Trash2 size={14} />
                                            </button>}
                                        </div>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                )}
            </div>
        </div>
    );
};

export default Channels;
