import React, { useEffect, useState } from 'react';
import { BarChart3, Cable, CheckCircle2, ExternalLink, LogOut, Mic, Plus, RefreshCw, Server, Trash2, Upload, Zap } from 'lucide-react';
import { api } from '../api';
import { ConnectorItem, ConnectorTemplate } from '../types';

export const ConnectorsView: React.FC = () => {
  const isLocalHost = ['localhost', '127.0.0.1'].includes(window.location.hostname);
  const youtubeRedirectUri = isLocalHost
    ? 'http://localhost:8000/api/connectors/youtube/oauth/callback'
    : `${window.location.origin}/api/connectors/youtube/oauth/callback`;
  const [connectors, setConnectors] = useState<ConnectorItem[]>([]);
  const [templates, setTemplates] = useState<ConnectorTemplate[]>([]);
  const [drafts, setDrafts] = useState<Record<string, { config: Record<string, any>; secrets: Record<string, string> }>>({});
  const [busyId, setBusyId] = useState<string>('');
  const [toast, setToast] = useState('');
  const [showAddModal, setShowAddModal] = useState(false);

  const [vidiqMode, setVidiqMode] = useState<'signin' | 'signup'>('signin');
  const [vidiqEmail, setVidiqEmail] = useState('');
  const [vidiqPassword, setVidiqPassword] = useState('');
  const [vidiqChannel, setVidiqChannel] = useState('');

  const [elTab, setElTab] = useState<'signin' | 'api'>('signin');
  const [elMode, setElMode] = useState<'signin' | 'signup'>('signin');
  const [elEmail, setElEmail] = useState('');
  const [elPassword, setElPassword] = useState('');
  const [elFreeVoice, setElFreeVoice] = useState('hi-IN-MadhurNeural');

  const [ytTab, setYtTab] = useState<'direct' | 'google'>('direct');
  const [ytMode, setYtMode] = useState<'signup' | 'signin'>('signup');
  const [ytEmail, setYtEmail] = useState('');
  const [ytPassword, setYtPassword] = useState('');
  const [ytChannelUrl, setYtChannelUrl] = useState('');
  const [ytPasteUrl, setYtPasteUrl] = useState('');

  const [localhostServices, setLocalhostServices] = useState<any[]>([]);

  const [newConn, setNewConn] = useState({
    name: '',
    category: 'custom',
    kind: 'custom_http',
    description: '',
    base_url: '',
    api_key: '',
    webhook_url: '',
    text_model: '',
  });

  const load = async () => {
    const res = await api.getConnectors();
    setConnectors(res.connectors || []);
    setTemplates(res.templates || []);
    const init: any = {};
    for (const c of res.connectors || []) {
      init[c.id] = { config: { ...(c.config || {}) }, secrets: {} };
    }
    setDrafts(init);
  };

  useEffect(() => {
    load().catch(() => {});
  }, []);

  const updateDraft = (id: string, fieldType: 'config' | 'secrets', key: string, val: any) => {
    setDrafts((prev) => ({
      ...prev,
      [id]: {
        config: fieldType === 'config' ? { ...prev[id]?.config, [key]: val } : prev[id]?.config || {},
        secrets: fieldType === 'secrets' ? { ...prev[id]?.secrets, [key]: val } : prev[id]?.secrets || {},
      },
    }));
  };

  const handleSaveAndTest = async (id: string) => {
    setBusyId(id);
    setToast('');
    try {
      const d = drafts[id];
      await api.saveConnector(id, d?.config, d?.secrets);
      const res = await api.testConnector(id);
      setToast(res.ok ? `✅ ${id} connected and verified!` : `⚠️ ${id}: ${res.error}`);
      await load();
    } catch (err: any) {
      setToast(`❌ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleAutoDetect = async () => {
    setBusyId('autodetect');
    try {
      const res = await api.autoDetect();
      setToast(
        `Auto-scan complete: Ollama models [${(res.ollama_models || []).join(', ') || 'none'}], Env keys [${(res.env_keys_found || []).join(', ') || 'none'}]`
      );
      await load();
    } finally {
      setBusyId('');
    }
  };

  const handleYouTubeOAuth = async () => {
    setBusyId('youtube_oauth');
    try {
      const d = drafts['youtube'];
      await api.saveConnector(
        'youtube',
        { ...d?.config, redirect_uri: youtubeRedirectUri },
        d?.secrets
      );
      const res = await api.startYoutubeOAuth();
      window.open(res.auth_url, '_blank', 'noopener,noreferrer');
      setToast('Opened Google OAuth window. Complete sign-in, then click Save & Test Connection.');
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleYouTubeLoopbackOAuth = async () => {
    setBusyId('youtube_loopback');
    setToast('Opening Google Sign-In in your browser — select your YouTube channel and click Allow...');
    try {
      const d = drafts['youtube'];
      await api.saveConnector('youtube', d?.config, d?.secrets);
      const res = await api.startYoutubeLoopbackOAuth();
      setToast(`✅ Full YouTube Studio Access granted for "${res.channel_title}" (Upload/Edit/Delete/Analytics active)!`);
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleYouTubeDirectAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyId('youtube');
    setToast('');
    try {
      await api.youtubeAuth({
        mode: ytMode,
        email: ytEmail,
        password: ytPassword,
        channel_url: ytChannelUrl || drafts['youtube']?.config?.channel_url || '',
      });
      setYtPassword('');
      setToast('✅ Signed in to YouTube Channel! Full channel scan & Kairo coaching activated.');
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleYouTubeSignout = async () => {
    setBusyId('youtube');
    await api.youtubeSignout();
    setToast('Signed out of YouTube connector.');
    await load();
    setBusyId('');
  };

  const handleYouTubeManualExchange = async () => {
    if (!ytPasteUrl.trim()) return;
    setBusyId('youtube_exchange');
    setToast('');
    try {
      const res = await api.exchangeYoutubeOAuthManual(ytPasteUrl.trim());
      setYtPasteUrl('');
      setToast(`✅ Connected "${res.channel_title}" with full YouTube permissions!`);
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleVidiqAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyId('vidiq');
    setToast('');
    try {
      await api.vidiqAuth({
        mode: vidiqMode,
        email: vidiqEmail,
        password: vidiqPassword,
        channel_url: vidiqChannel,
      });
      setVidiqPassword('');
      setToast('✅ VidIQ Growth & YT Analytics connected (0 VidIQ Credits used)!');
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleVidiqSignout = async () => {
    setBusyId('vidiq');
    await api.vidiqSignout();
    setToast('Signed out of VidIQ Growth.');
    await load();
    setBusyId('');
  };

  const handleElevenLabsAuth = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusyId('elevenlabs');
    setToast('');
    try {
      await api.elevenlabsAuth({
        mode: elMode,
        email: elEmail,
        password: elPassword,
        free_voice: elFreeVoice,
      });
      setElPassword('');
      setToast('✅ Signed in to Voice Studio! Free Hindi Neural Voice is active (no API key needed).');
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const handleElevenLabsSignout = async () => {
    setBusyId('elevenlabs');
    await api.elevenlabsSignout();
    setToast('Signed out of Voice Studio.');
    await load();
    setBusyId('');
  };

  const handleScanLocalhost = async () => {
    setBusyId('localhost_scan');
    setToast('');
    try {
      const res = await api.scanLocalhostPorts();
      setLocalhostServices(res.services || []);
      setToast(
        res.services?.length
          ? `✅ Found ${res.services.length} running localhost server(s)! Click any detected service to apply.`
          : 'No local API ports responded right now — enter any http://localhost:<PORT> URL manually.'
      );
    } finally {
      setBusyId('');
    }
  };

  const handleUploadClientJson = async (file: File | undefined) => {
    if (!file) return;
    setBusyId('youtube');
    try {
      await api.uploadYoutubeClientJson(file);
      setToast('✅ Google OAuth client_secret.json imported! Click "Connect YouTube via Google OAuth".');
      await load();
    } catch (err: any) {
      setToast(`⚠️ ${err.message}`);
    } finally {
      setBusyId('');
    }
  };

  const applyTemplate = (tpl: ConnectorTemplate) => {
    setNewConn({
      name: tpl.name,
      category: tpl.category,
      kind: tpl.kind,
      description: tpl.description,
      base_url: tpl.default_config.base_url || '',
      api_key: '',
      webhook_url: tpl.default_config.webhook_url || '',
      text_model: tpl.default_config.text_model || '',
    });
  };

  const handleCreateCustom = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newConn.name.trim()) return;
    const config: Record<string, any> = {};
    if (newConn.base_url) config.base_url = newConn.base_url;
    if (newConn.webhook_url) config.webhook_url = newConn.webhook_url;
    if (newConn.kind === 'tts_localhost') {
      config.service_type = 'tts_localhost';
      config.tts_path = '/audio/speech';
      config.tts_voice = 'af_heart';
      config.test_path = '/audio/voices';
    }
    if (newConn.text_model) {
      config.text_model = newConn.text_model;
      config.vision_model = newConn.text_model;
    }
    const secrets: Record<string, string> = {};
    if (newConn.api_key) secrets.api_key = newConn.api_key;
    await api.addCustomConnector({
      name: newConn.name,
      category: newConn.category,
      kind: newConn.kind,
      description: newConn.description || 'Custom connector added via Studio Hub',
      config,
      secrets,
    });
    setShowAddModal(false);
    setNewConn({ name: '', category: 'custom', kind: 'custom_http', description: '', base_url: '', api_key: '', webhook_url: '', text_model: '' });
    setToast('✅ New connector added! Test it below.');
    await load();
  };

  return (
    <div className="p-5 max-w-7xl mx-auto space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h2 className="text-xl font-extrabold text-white flex items-center gap-2">
            <Cable className="w-5 h-5 text-amber-400" />
            Connectors Hub (ChatGPT-Style Apps & APIs)
          </h2>
          <p className="text-xs text-slate-400">
            Connect your Localhost API (FreeLLMAPI, LM Studio, Ollama), Voice Studio, YouTube OAuth, VidIQ Growth, or any custom REST/Webhook endpoints.
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={handleAutoDetect}
            disabled={busyId === 'autodetect'}
            className="px-3.5 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-slate-200 flex items-center gap-1.5 cursor-pointer"
          >
            <Zap className="w-3.5 h-3.5 text-emerald-400" />
            Auto-Detect Local Models & Keys
          </button>
          <button
            onClick={() => setShowAddModal(true)}
            className="px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold flex items-center gap-1.5 cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Connector
          </button>
        </div>
      </div>

      {toast && (
        <div className="px-4 py-2.5 rounded-xl bg-[#162033] border border-slate-700 text-xs text-slate-100">
          {toast}
        </div>
      )}

      <div className="grid md:grid-cols-2 gap-4">
        {connectors.map((c) => {
          const d = drafts[c.id] || { config: c.config || {}, secrets: {} };
          const voices: Array<{ voice_id: string; name: string }> = c.config?.voices_cache || [];
          const models: string[] = c.config?.available_models || [];

          return (
            <div key={c.id} className="rounded-2xl bg-[#151b2b] border border-slate-800 p-4 flex flex-col justify-between gap-3 shadow-lg">
              <div className="space-y-2">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <div className="flex items-center gap-2">
                      <span className="text-sm font-extrabold text-white">{c.name}</span>
                      <span
                        className={`px-2 py-0.5 rounded-full text-[10px] font-bold flex items-center gap-1 ${
                          c.status === 'connected'
                            ? 'bg-emerald-500/20 text-emerald-300'
                            : c.status === 'error'
                            ? 'bg-rose-500/20 text-rose-300'
                            : 'bg-slate-800 text-slate-400'
                        }`}
                      >
                        {c.status === 'connected' && <CheckCircle2 className="w-3 h-3" />}
                        {c.status}
                      </span>
                    </div>
                    <p className="text-[11px] text-slate-400 mt-0.5">{c.description}</p>
                  </div>
                  {c.is_custom && (
                    <button
                      onClick={async () => {
                        await api.deleteCustomConnector(c.id);
                        await load();
                      }}
                      className="p-1.5 rounded-lg text-rose-400 hover:bg-rose-500/15 cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>

                {/* Connector-Specific Controls */}
                {c.id === 'vidiq' && (
                  <div className="space-y-2.5 pt-1">
                    <div className="flex items-center justify-between text-[11px] bg-[#0e1422] px-3 py-1.5 rounded-lg border border-emerald-500/25">
                      <span className="text-emerald-300 font-bold flex items-center gap-1.5">
                        <BarChart3 className="w-3.5 h-3.5" />
                        0 VidIQ Credits Mode · Free Analytics, SEO & Uploads
                      </span>
                      <a
                        href={vidiqMode === 'signup' ? 'https://app.vidiq.com/auth/signup' : 'https://app.vidiq.com/auth/login'}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sky-300 hover:underline flex items-center gap-1"
                      >
                        VidIQ Web <ExternalLink className="w-3 h-3" />
                      </a>
                    </div>

                    {c.status === 'connected' && c.config?.account_email ? (
                      <div className="p-3 rounded-xl bg-[#0d111a] border border-emerald-500/30 flex items-center justify-between gap-2">
                        <div className="text-xs">
                          <div className="font-bold text-white">Signed in as {c.config.account_email}</div>
                          <div className="text-[11px] text-slate-400">
                            Channel: {c.config.channel_url || 'Connect channel URL or Google OAuth below'}
                          </div>
                        </div>
                        <button
                          type="button"
                          onClick={handleVidiqSignout}
                          className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold text-slate-200 flex items-center gap-1 cursor-pointer"
                        >
                          <LogOut className="w-3.5 h-3.5" /> Sign Out
                        </button>
                      </div>
                    ) : (
                      <form onSubmit={handleVidiqAuth} className="space-y-2">
                        <div className="grid grid-cols-2 gap-1 bg-[#0d111a] p-1 rounded-lg border border-slate-800">
                          <button
                            type="button"
                            onClick={() => setVidiqMode('signin')}
                            className={`py-1 rounded-md text-[11px] font-bold cursor-pointer ${
                              vidiqMode === 'signin' ? 'bg-sky-500 text-slate-950' : 'text-slate-400'
                            }`}
                          >
                            Sign In
                          </button>
                          <button
                            type="button"
                            onClick={() => setVidiqMode('signup')}
                            className={`py-1 rounded-md text-[11px] font-bold cursor-pointer ${
                              vidiqMode === 'signup' ? 'bg-sky-500 text-slate-950' : 'text-slate-400'
                            }`}
                          >
                            Sign Up (Free)
                          </button>
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <input
                            type="email"
                            required
                            placeholder="Email address..."
                            value={vidiqEmail}
                            onChange={(e) => setVidiqEmail(e.target.value)}
                            className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                          <input
                            type="password"
                            required
                            placeholder="Password..."
                            value={vidiqPassword}
                            onChange={(e) => setVidiqPassword(e.target.value)}
                            className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                        </div>
                        <div className="flex gap-2">
                          <input
                            placeholder="Your YT Channel URL / @handle (optional)"
                            value={vidiqChannel}
                            onChange={(e) => setVidiqChannel(e.target.value)}
                            className="flex-1 px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                          <button
                            disabled={busyId === 'vidiq'}
                            type="submit"
                            className="px-3.5 py-1.5 rounded-lg bg-sky-500 hover:bg-sky-400 text-slate-950 text-xs font-extrabold cursor-pointer"
                          >
                            {vidiqMode === 'signup' ? 'Create & Connect' : 'Sign In & Connect'}
                          </button>
                        </div>
                      </form>
                    )}
                  </div>
                )}

                {c.id === 'elevenlabs' && (
                  <div className="space-y-2.5 pt-1">
                    <div className="flex items-center justify-between text-[10.5px] bg-[#0e1422] px-3 py-1.5 rounded-lg border border-amber-500/25">
                      <span className="text-amber-300 font-bold flex items-center gap-1.5">
                        <Mic className="w-3.5 h-3.5" />
                        Sign In (Free Hindi Voice) or API Key
                      </span>
                      <div className="flex items-center gap-2">
                        <a href="https://elevenlabs.io/app/sign-in" target="_blank" rel="noreferrer" className="text-sky-300 hover:underline flex items-center gap-0.5">
                          ElevenLabs Login <ExternalLink className="w-2.5 h-2.5" />
                        </a>
                        <a href="https://elevenlabs.io/app/settings/api-keys" target="_blank" rel="noreferrer" className="text-slate-400 hover:text-white">
                          API Keys ↗
                        </a>
                      </div>
                    </div>

                    <div className="grid grid-cols-2 gap-1 bg-[#0d111a] p-1 rounded-lg border border-slate-800">
                      <button
                        type="button"
                        onClick={() => {
                          setElTab('signin');
                          updateDraft(c.id, 'config', 'voice_mode', 'free_signin');
                        }}
                        className={`py-1 rounded-md text-[11px] font-bold cursor-pointer ${
                          elTab === 'signin' ? 'bg-amber-500 text-slate-950' : 'text-slate-400'
                        }`}
                      >
                        Sign In / Up (No API Key)
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setElTab('api');
                          updateDraft(c.id, 'config', 'voice_mode', 'api_key');
                        }}
                        className={`py-1 rounded-md text-[11px] font-bold cursor-pointer ${
                          elTab === 'api' ? 'bg-amber-500 text-slate-950' : 'text-slate-400'
                        }`}
                      >
                        ElevenLabs API Key
                      </button>
                    </div>

                    {elTab === 'signin' ? (
                      c.status === 'connected' && c.config?.account_email ? (
                        <div className="p-3 rounded-xl bg-[#0d111a] border border-emerald-500/30 flex items-center justify-between gap-2">
                          <div className="text-xs">
                            <div className="font-bold text-white">Signed in as {c.config.account_email}</div>
                            <div className="text-[11px] text-emerald-300">
                              Active Voice: {c.config.free_voice || 'hi-IN-MadhurNeural'} (0 API Key Needed)
                            </div>
                          </div>
                          <button
                            type="button"
                            onClick={handleElevenLabsSignout}
                            className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold text-slate-200 flex items-center gap-1 cursor-pointer"
                          >
                            <LogOut className="w-3.5 h-3.5" /> Sign Out
                          </button>
                        </div>
                      ) : (
                        <form onSubmit={handleElevenLabsAuth} className="space-y-2">
                          <div className="grid grid-cols-2 gap-1 bg-[#0d111a] p-1 rounded-lg border border-slate-800">
                            <button
                              type="button"
                              onClick={() => setElMode('signin')}
                              className={`py-1 rounded text-[10.5px] font-bold cursor-pointer ${
                                elMode === 'signin' ? 'bg-slate-700 text-white' : 'text-slate-400'
                              }`}
                            >
                              Sign In
                            </button>
                            <button
                              type="button"
                              onClick={() => setElMode('signup')}
                              className={`py-1 rounded text-[10.5px] font-bold cursor-pointer ${
                                elMode === 'signup' ? 'bg-slate-700 text-white' : 'text-slate-400'
                              }`}
                            >
                              Sign Up (Free)
                            </button>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <input
                              type="email"
                              required
                              placeholder="Email address..."
                              value={elEmail}
                              onChange={(e) => setElEmail(e.target.value)}
                              className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            />
                            <input
                              type="password"
                              required
                              placeholder="Password..."
                              value={elPassword}
                              onChange={(e) => setElPassword(e.target.value)}
                              className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            />
                          </div>
                          <div className="flex gap-2">
                            <select
                              value={elFreeVoice}
                              onChange={(e) => setElFreeVoice(e.target.value)}
                              className="flex-1 px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            >
                              <option value="hi-IN-MadhurNeural">Madhur (Male · Hinglish Natural)</option>
                              <option value="hi-IN-SwaraNeural">Swara (Female · Hinglish Crisp)</option>
                              <option value="en-IN-PrabhatNeural">Prabhat (Male · Indian English/Hinglish)</option>
                              <option value="en-IN-NeerjaNeural">Neerja (Female · Indian English/Hinglish)</option>
                              <option value="en-IN-NeerjaExpressiveNeural">Neerja Expressive (Female · Hype)</option>
                            </select>
                            <button
                              disabled={busyId === 'elevenlabs'}
                              type="submit"
                              className="px-3.5 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-extrabold cursor-pointer"
                            >
                              {elMode === 'signup' ? 'Create & Activate' : 'Sign In & Activate'}
                            </button>
                          </div>
                        </form>
                      )
                    ) : (
                      <>
                        <input
                          type="password"
                          placeholder={c.secrets_masked?.api_key ? `API Key (${c.secrets_masked.api_key})` : 'ElevenLabs xi-api-key...'}
                          value={d.secrets.api_key || ''}
                          onChange={(e) => updateDraft(c.id, 'secrets', 'api_key', e.target.value)}
                          className="w-full px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                        />
                        <div className="grid grid-cols-2 gap-2">
                          <select
                            value={d.config.voice_id || ''}
                            onChange={(e) => {
                              const v = voices.find((x) => x.voice_id === e.target.value);
                              updateDraft(c.id, 'config', 'voice_id', e.target.value);
                              if (v) updateDraft(c.id, 'config', 'voice_name', v.name);
                            }}
                            className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          >
                            <option value="">{voices.length ? 'Select ElevenLabs Voice' : 'Test Key to Load Voices'}</option>
                            {voices.map((v) => (
                              <option key={v.voice_id} value={v.voice_id}>
                                {v.name}
                              </option>
                            ))}
                          </select>
                          <select
                            value={d.config.model_id || 'eleven_multilingual_v2'}
                            onChange={(e) => updateDraft(c.id, 'config', 'model_id', e.target.value)}
                            className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          >
                            <option value="eleven_multilingual_v2">eleven_multilingual_v2 (Best Hindi)</option>
                            <option value="eleven_flash_v2_5">eleven_flash_v2_5 (Fast)</option>
                          </select>
                        </div>
                      </>
                    )}
                  </div>
                )}

                {c.id === 'localhost_api' && (
                  <div className="space-y-2 pt-1">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-[10.5px] text-emerald-300 font-semibold flex items-center gap-1">
                        <Server className="w-3.5 h-3.5" />
                        Use ANY localhost API (LLM, TTS, Vision, n8n, REST)
                      </span>
                      <button
                        type="button"
                        onClick={handleScanLocalhost}
                        disabled={busyId === 'localhost_scan'}
                        className="px-2.5 py-1 rounded-lg bg-emerald-500/20 hover:bg-emerald-500/30 border border-emerald-500/40 text-emerald-300 text-[10.5px] font-bold cursor-pointer"
                      >
                        {busyId === 'localhost_scan' ? 'Scanning...' : 'Scan Localhost Ports'}
                      </button>
                    </div>

                    {localhostServices.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {localhostServices.map((svc, idx) => (
                          <button
                            key={idx}
                            type="button"
                            onClick={() => {
                              updateDraft(c.id, 'config', 'base_url', svc.base_url);
                              updateDraft(c.id, 'config', 'service_type', svc.service_type);
                              updateDraft(c.id, 'config', 'test_path', svc.test_path);
                            }}
                            className="px-2 py-0.5 rounded bg-[#0d111a] border border-emerald-500/40 text-[10px] text-emerald-200 hover:bg-emerald-500/15 cursor-pointer"
                          >
                            :{svc.port} {svc.label}
                          </button>
                        ))}
                      </div>
                    )}

                    <div className="grid grid-cols-2 gap-2">
                      <select
                        value={d.config.service_type || 'llm_openai'}
                        onChange={(e) => {
                          const st = e.target.value;
                          updateDraft(c.id, 'config', 'service_type', st);
                          updateDraft(c.id, 'config', 'test_path', st === 'tts_localhost' ? '/audio/voices' : '/models');
                        }}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      >
                        <option value="llm_openai">LLM / Vision (OpenAI-Compatible)</option>
                        <option value="tts_localhost">Localhost TTS (Kokoro / Piper)</option>
                        <option value="rest_custom">Custom REST / Local Webhook</option>
                      </select>
                      <input
                        placeholder="http://localhost:1234/v1"
                        value={d.config.base_url || ''}
                        onChange={(e) => updateDraft(c.id, 'config', 'base_url', e.target.value)}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        placeholder={d.config.service_type === 'tts_localhost' ? 'TTS Voice (e.g. af_heart)' : 'Text Model (e.g. auto)'}
                        value={d.config.service_type === 'tts_localhost' ? (d.config.tts_voice || '') : (d.config.text_model || '')}
                        onChange={(e) =>
                          updateDraft(
                            c.id,
                            'config',
                            d.config.service_type === 'tts_localhost' ? 'tts_voice' : 'text_model',
                            e.target.value
                          )
                        }
                        list={`models-${c.id}`}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                      <input
                        type="password"
                        placeholder={c.secrets_masked?.api_key ? `API Key (${c.secrets_masked.api_key})` : 'Optional API Key / Bearer Token'}
                        value={d.secrets.api_key || ''}
                        onChange={(e) => updateDraft(c.id, 'secrets', 'api_key', e.target.value)}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                    </div>
                    {d.config.service_type !== 'tts_localhost' && (
                      <input
                        placeholder="Vision Model (e.g. nemotron-3.5-super-vl or auto)"
                        value={d.config.vision_model || ''}
                        onChange={(e) => updateDraft(c.id, 'config', 'vision_model', e.target.value)}
                        list={`models-${c.id}`}
                        className="w-full px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                    )}
                    <datalist id={`models-${c.id}`}>
                      {models.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </div>
                )}

                {c.id === 'youtube' && (
                  <div className="space-y-2.5 pt-1">
                    <div className="flex gap-1.5 bg-[#0d111a] p-1 rounded-xl border border-slate-800">
                      <button
                        type="button"
                        onClick={() => setYtTab('direct')}
                        className={`flex-1 py-1 rounded-lg text-[10.5px] font-bold cursor-pointer ${
                          ytTab === 'direct' ? 'bg-red-600 text-white' : 'text-slate-400 hover:text-white'
                        }`}
                      >
                        YouTube Sign Up / Sign In
                      </button>
                      <button
                        type="button"
                        onClick={() => setYtTab('google')}
                        className={`flex-1 py-1 rounded-lg text-[10.5px] font-bold cursor-pointer ${
                          ytTab === 'google' ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-white'
                        }`}
                      >
                        Google Access (Upload/Edit/Delete)
                      </button>
                    </div>

                    {ytTab === 'direct' ? (
                      (c.config?.account_email || c.secrets_configured?.includes('oauth_token_json')) ? (
                        <div className="p-3 rounded-xl bg-[#0d111a] border border-emerald-500/35 space-y-2">
                          <div className="flex items-center justify-between gap-2">
                            <div className="text-xs">
                              <div className="font-bold text-white">
                                {c.config?.channel_title || c.config?.account_email || 'YouTube Connected'}
                              </div>
                              <div className="text-[11px] text-emerald-300">
                                {c.secrets_configured?.includes('oauth_token_json')
                                  ? 'Full Google API Connected: Analyze, Edit, Upload, Delete & Audience Analytics'
                                  : `Channel Analytics Active (${c.config?.channel_url || 'Set @handle in Channel Intel'})`}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={handleYouTubeSignout}
                              className="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-bold text-slate-200 flex items-center gap-1 cursor-pointer"
                            >
                              <LogOut className="w-3.5 h-3.5" /> Sign Out
                            </button>
                          </div>
                          {!c.secrets_configured?.includes('oauth_token_json') && (
                            <button
                              type="button"
                              onClick={() => {
                                if (c.config?.client_type === 'installed') {
                                  handleYouTubeLoopbackOAuth();
                                } else {
                                  setYtTab('google');
                                  handleYouTubeOAuth();
                                }
                              }}
                              className="w-full py-1.5 rounded-lg bg-red-600/90 hover:bg-red-500 text-white text-[11px] font-bold cursor-pointer"
                            >
                              {busyId === 'youtube_oauth' || busyId === 'youtube_loopback'
                                ? 'Opening Google Sign-In...'
                                : 'Grant Upload / Edit / Delete Permission via Google OAuth'}
                            </button>
                          )}
                        </div>
                      ) : (
                        <form onSubmit={handleYouTubeDirectAuth} className="space-y-2">
                          <div className="grid grid-cols-2 gap-1 bg-[#0d111a] p-1 rounded-lg border border-slate-800">
                            <button
                              type="button"
                              onClick={() => setYtMode('signup')}
                              className={`py-1 rounded text-[10.5px] font-bold cursor-pointer ${
                                ytMode === 'signup' ? 'bg-red-600 text-white' : 'text-slate-400'
                              }`}
                            >
                              YouTube Sign Up
                            </button>
                            <button
                              type="button"
                              onClick={() => setYtMode('signin')}
                              className={`py-1 rounded text-[10.5px] font-bold cursor-pointer ${
                                ytMode === 'signin' ? 'bg-slate-700 text-white' : 'text-slate-400'
                              }`}
                            >
                              Sign In
                            </button>
                          </div>
                          <div className="grid grid-cols-2 gap-2">
                            <input
                              type="email"
                              required
                              placeholder="YouTube Google Email..."
                              value={ytEmail}
                              onChange={(e) => setYtEmail(e.target.value)}
                              className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            />
                            <input
                              type="password"
                              required
                              placeholder="Password..."
                              value={ytPassword}
                              onChange={(e) => setYtPassword(e.target.value)}
                              className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            />
                          </div>
                          <div className="flex gap-2">
                            <input
                              placeholder="Your YT Channel URL or @handle (e.g. @mychannel)"
                              value={ytChannelUrl || d.config.channel_url || ''}
                              onChange={(e) => {
                                setYtChannelUrl(e.target.value);
                                updateDraft(c.id, 'config', 'channel_url', e.target.value);
                              }}
                              className="flex-1 px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            />
                            <button
                              disabled={busyId === 'youtube'}
                              type="submit"
                              className="px-3.5 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-extrabold cursor-pointer"
                            >
                              {ytMode === 'signup' ? 'Sign Up & Connect' : 'Sign In & Connect'}
                            </button>
                          </div>
                        </form>
                      )
                    ) : (
                      <div className="space-y-2">
                        <div className="grid grid-cols-3 gap-2">
                          <input
                            placeholder="Your Channel URL / @handle"
                            value={d.config.channel_url || ''}
                            onChange={(e) => updateDraft(c.id, 'config', 'channel_url', e.target.value)}
                            className="col-span-2 px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                          <select
                            value={d.config.client_type || 'web'}
                            onChange={(e) => updateDraft(c.id, 'config', 'client_type', e.target.value)}
                            className="px-2 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                            title="Google Cloud OAuth Client Type"
                          >
                            <option value="web">Web App Client</option>
                            <option value="installed">Desktop App Client</option>
                          </select>
                        </div>
                        <div className="grid grid-cols-2 gap-2">
                          <input
                            placeholder="Google OAuth Client ID"
                            value={d.config.client_id || ''}
                            onChange={(e) => updateDraft(c.id, 'config', 'client_id', e.target.value)}
                            className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                          <input
                            type="password"
                            placeholder={c.secrets_masked?.client_secret ? `Secret (${c.secrets_masked.client_secret})` : 'Google Client Secret'}
                            value={d.secrets.client_secret || ''}
                            onChange={(e) => updateDraft(c.id, 'secrets', 'client_secret', e.target.value)}
                            className="px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                          />
                        </div>

                        <div className="p-2.5 rounded-xl bg-[#0d111a] border border-amber-500/30 space-y-1.5">
                          <div className="text-[10.5px] font-bold text-amber-300">
                            Exact Redirect URI for Google Cloud Console (fix redirect_uri_mismatch):
                          </div>
                          <div className="flex gap-1.5">
                            <input
                              value={youtubeRedirectUri}
                              onChange={(e) => updateDraft(c.id, 'config', 'redirect_uri', e.target.value)}
                              className="flex-1 px-2.5 py-1 rounded bg-[#151b2b] border border-slate-700 text-[10.5px] font-mono text-cyan-200"
                            />
                            <button
                              type="button"
                              onClick={() => {
                                navigator.clipboard?.writeText(youtubeRedirectUri);
                                setToast(`Copied: ${youtubeRedirectUri} — paste in Google Cloud Authorized redirect URIs!`);
                              }}
                              className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 text-[10.5px] font-bold text-white cursor-pointer"
                            >
                              Copy URI
                            </button>
                          </div>
                          <div className="text-[10px] text-slate-400 leading-snug">
                            Add this URI under Google Cloud Console → Credentials → your OAuth Client → <b>Authorized redirect URIs</b>, and add your Gmail under <b>Test users</b>. Or create a <b>Desktop app</b> Client ID instead (no URI needed).
                          </div>
                        </div>

                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            disabled={busyId === 'youtube_oauth' || busyId === 'youtube_loopback'}
                            onClick={() => (d.config.client_type === 'installed' ? handleYouTubeLoopbackOAuth() : handleYouTubeOAuth())}
                            className="px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-500 text-white text-xs font-bold flex items-center gap-1.5 cursor-pointer"
                          >
                            <ExternalLink className="w-3.5 h-3.5" />
                            {d.config.client_type === 'installed'
                              ? 'Desktop 1-Click Google Sign-In'
                              : 'Connect YouTube (Google Web OAuth)'}
                          </button>
                          <label className="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-bold flex items-center gap-1.5 cursor-pointer">
                            <Upload className="w-3.5 h-3.5" />
                            Import client_secret.json
                            <input
                              type="file"
                              accept=".json,application/json"
                              className="hidden"
                              onChange={(e) => handleUploadClientJson(e.target.files?.[0])}
                            />
                          </label>
                        </div>

                        <div className="flex gap-1.5 pt-1">
                          <input
                            placeholder="Optional fallback: paste redirected ?code=... URL here"
                            value={ytPasteUrl}
                            onChange={(e) => setYtPasteUrl(e.target.value)}
                            className="flex-1 px-2.5 py-1 rounded-lg bg-[#0d111a] border border-slate-700 text-[10.5px] text-white"
                          />
                          <button
                            type="button"
                            disabled={busyId === 'youtube_exchange' || !ytPasteUrl.trim()}
                            onClick={handleYouTubeManualExchange}
                            className="px-2.5 py-1 rounded-lg bg-emerald-600/85 hover:bg-emerald-500 disabled:opacity-40 text-white text-[10.5px] font-bold cursor-pointer"
                          >
                            Complete Code
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                )}

                {(c.id === 'openai' || c.kind === 'openai_compatible') && (
                  <div className="space-y-2 pt-1">
                    <input
                      type="password"
                      placeholder={c.secrets_masked?.api_key ? `API Key (${c.secrets_masked.api_key})` : 'Enter API Key...'}
                      value={d.secrets.api_key || ''}
                      onChange={(e) => updateDraft(c.id, 'secrets', 'api_key', e.target.value)}
                      className="w-full px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                    />
                    <div className="grid grid-cols-2 gap-2">
                      <input
                        placeholder="Text Model (e.g. gpt-4o-mini)"
                        value={d.config.text_model || ''}
                        onChange={(e) => updateDraft(c.id, 'config', 'text_model', e.target.value)}
                        list={`models-${c.id}`}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                      <input
                        placeholder="Vision Model"
                        value={d.config.vision_model || ''}
                        onChange={(e) => updateDraft(c.id, 'config', 'vision_model', e.target.value)}
                        list={`models-${c.id}`}
                        className="px-2.5 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                      />
                    </div>
                    <datalist id={`models-${c.id}`}>
                      {models.map((m) => (
                        <option key={m} value={m} />
                      ))}
                    </datalist>
                  </div>
                )}

                {c.id === 'ollama' && (
                  <div className="space-y-2 pt-1">
                    <input
                      placeholder="Ollama Base URL"
                      value={d.config.base_url || 'http://localhost:11434'}
                      onChange={(e) => updateDraft(c.id, 'config', 'base_url', e.target.value)}
                      className="w-full px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                    />
                    {models.length > 0 && (
                      <div className="text-[10.5px] text-emerald-300">
                        Detected local models: {models.join(', ')}
                      </div>
                    )}
                  </div>
                )}

                {c.is_custom && !['openai_compatible', 'tts_localhost', 'localhost_bridge'].includes(c.kind) && (
                  <div className="space-y-2 pt-1">
                    <input
                      placeholder="Endpoint / Webhook URL"
                      value={d.config.webhook_url || d.config.base_url || ''}
                      onChange={(e) =>
                        updateDraft(c.id, 'config', c.kind === 'webhook' ? 'webhook_url' : 'base_url', e.target.value)
                      }
                      className="w-full px-3 py-1.5 rounded-lg bg-[#0d111a] border border-slate-700 text-xs text-white"
                    />
                  </div>
                )}

                {c.last_error && <div className="text-[10.5px] text-rose-400">{c.last_error}</div>}
              </div>

              {c.kind !== 'builtin' && (
                <div className="flex justify-end pt-2 border-t border-slate-800/80">
                  <button
                    disabled={busyId === c.id}
                    onClick={() => handleSaveAndTest(c.id)}
                    className="px-3.5 py-1.5 rounded-xl bg-slate-800 hover:bg-slate-700 text-xs font-bold text-white flex items-center gap-1.5 cursor-pointer"
                  >
                    <RefreshCw className={`w-3 h-3 ${busyId === c.id ? 'animate-spin' : ''}`} />
                    Save & Test Connection
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Add Custom Connector Modal (ChatGPT-Style Connector Store + Custom API) */}
      {showAddModal && (
        <div
          className="fixed inset-0 z-50 bg-black/75 flex items-center justify-center p-4"
          onClick={() => setShowAddModal(false)}
        >
          <div
            className="bg-[#151b2b] border border-slate-700 rounded-2xl max-w-xl w-full p-5 space-y-4"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between">
              <h3 className="text-base font-extrabold text-white">Add Connector Automatically</h3>
              <button onClick={() => setShowAddModal(false)} className="text-xs text-slate-400 hover:text-white cursor-pointer">
                Close
              </button>
            </div>

            <div className="flex flex-wrap gap-1.5">
              {templates.map((tpl) => (
                <button
                  key={tpl.template_id}
                  type="button"
                  onClick={() => applyTemplate(tpl)}
                  className="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-[11px] font-semibold text-amber-300 cursor-pointer"
                >
                  + {tpl.name}
                </button>
              ))}
            </div>

            <form onSubmit={handleCreateCustom} className="space-y-3">
              <input
                required
                placeholder="Connector Name (e.g. OpenRouter, Discord, Custom API)"
                value={newConn.name}
                onChange={(e) => setNewConn({ ...newConn, name: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              />
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={newConn.kind}
                  onChange={(e) => setNewConn({ ...newConn, kind: e.target.value })}
                  className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
                >
                  <option value="openai_compatible">OpenAI-Compatible LLM / Localhost</option>
                  <option value="tts_localhost">Localhost TTS Voice Server</option>
                  <option value="webhook">Webhook / Notifier</option>
                  <option value="custom_http">Custom HTTP / Localhost / MCP API</option>
                </select>
                <input
                  placeholder="Model ID (if LLM)"
                  value={newConn.text_model}
                  onChange={(e) => setNewConn({ ...newConn, text_model: e.target.value })}
                  className="px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
                />
              </div>
              <input
                placeholder="Base URL or Webhook URL"
                value={newConn.kind === 'webhook' ? newConn.webhook_url : newConn.base_url}
                onChange={(e) =>
                  setNewConn({
                    ...newConn,
                    base_url: newConn.kind === 'webhook' ? '' : e.target.value,
                    webhook_url: newConn.kind === 'webhook' ? e.target.value : '',
                  })
                }
                className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              />
              <input
                type="password"
                placeholder="API Key / Bearer Token (optional)"
                value={newConn.api_key}
                onChange={(e) => setNewConn({ ...newConn, api_key: e.target.value })}
                className="w-full px-3 py-2 rounded-xl bg-[#0d111a] border border-slate-700 text-xs text-white"
              />
              <button
                type="submit"
                className="w-full py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold cursor-pointer"
              >
                Register Connector
              </button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
