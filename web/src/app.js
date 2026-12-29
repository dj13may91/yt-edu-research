import { onAuthStateChanged } from 'firebase/auth';
import {
  addDoc,
  collection,
  deleteDoc,
  doc,
  onSnapshot,
  query,
  setDoc,
  updateDoc,
  where,
} from 'firebase/firestore';
import { marked } from 'marked';
import {
  OperationType,
  auth,
  db,
  getStandaloneUrl,
  handleFirestoreError,
  isEmbeddedIframe,
  signInWithGoogle,
  signOutUser,
} from './firebase.js';

marked.setOptions({ gfm: true, breaks: false });

const SEO_CHECKLIST_KEY = 'yt_edu_seo_playlist_checklist_v1';

function loadSeoChecklist() {
  try {
    const raw = localStorage.getItem(SEO_CHECKLIST_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === 'object' ? parsed : {};
  } catch {
    return {};
  }
}

function saveSeoChecklist(map) {
  try {
    localStorage.setItem(SEO_CHECKLIST_KEY, JSON.stringify(map));
  } catch {
    // ignore storage quota / private mode errors
  }
}

const state = {
  tracks: [],
  activeTrackId: null,
  trackDetail: null,
  activeTab: 'analysis',
  analysisSubTab: 'overview',
  videoSearch: '',
  videoChannelFilter: 'all',
  videoDurationFilter: 'all',
  videoSort: 'views',
  user: null,
  notes: [],
  channelOverrides: new Map(), // key: `${trackId}::${channelKey}` -> doc
  trackSettings: new Map(), // key: trackId -> doc
  unsubs: [],
  statusBanner: null,
  authFallbackVisible: false,
  papersData: null,
  paperView: 'blueprints',
  paperSearch: '',
  paperClassFilter: 'all',
  paperTypeFilter: 'all',
  paperStatusFilter: 'all',
  seoStatusFilter: 'all',
  seoSearch: '',
  seoChecklist: loadSeoChecklist(),
};

function fmtTrackName(trackId) {
  return trackId
    .split('_')
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(' ');
}

function fmtNum(n) {
  const v = Number(n || 0);
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1_000) return `${(v / 1_000).toFixed(1)}K`;
  return String(v);
}

function fmtMin(sec) {
  const m = Math.round(Number(sec || 0) / 60);
  if (m >= 60) {
    const h = Math.floor(m / 60);
    const rem = m % 60;
    return `${h}h ${rem}m`;
  }
  return `${m}m`;
}

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function setBanner(kind, message) {
  state.statusBanner = message ? { kind, message } : null;
  renderBanner();
}

function renderBanner() {
  const el = document.getElementById('status-banner');
  if (!el) return;
  if (!state.statusBanner && !state.authFallbackVisible) {
    el.innerHTML = '';
    el.className = 'banner hidden';
    return;
  }
  const parts = [];
  if (state.statusBanner) {
    parts.push(`<span>${esc(state.statusBanner.message)}</span>`);
  }
  if (state.authFallbackVisible) {
    parts.push(
      `<a class="btn-link" href="${esc(getStandaloneUrl())}" target="_blank" rel="noopener noreferrer">Open in Browser to Sign In</a>`
    );
  }
  el.className = `banner ${state.statusBanner?.kind || 'info'}`;
  el.innerHTML = parts.join(' ');
}

async function ensureSignedIn() {
  if (auth.currentUser) return auth.currentUser;
  if (isEmbeddedIframe()) {
    state.authFallbackVisible = true;
    setBanner('info', 'Sign-in popups are blocked inside embedded previews.');
    return null;
  }
  try {
    const user = await signInWithGoogle();
    state.authFallbackVisible = false;
    setBanner('ok', user ? `Signed in as ${user.email}` : null);
    return user;
  } catch (err) {
    const code = err?.code || '';
    if (
      [
        'auth/popup-blocked',
        'auth/popup-closed-by-user',
        'auth/cancelled-popup-request',
        'auth/unauthorized-domain',
      ].includes(code)
    ) {
      state.authFallbackVisible = true;
      setBanner('error', `Sign-in could not complete (${code}). Open directly in a browser tab to sign in.`);
    } else {
      setBanner('error', `Sign-in failed: ${err?.message || String(err)}`);
    }
    return null;
  }
}

function clearSubscriptions() {
  for (const unsub of state.unsubs) {
    try {
      unsub();
    } catch {
      // ignore
    }
  }
  state.unsubs = [];
}

function startUserSubscriptions(user) {
  clearSubscriptions();
  if (!user) {
    state.notes = [];
    state.channelOverrides.clear();
    state.trackSettings.clear();
    render();
    return;
  }

  const notesQ = query(collection(db, 'research_notes'), where('ownerId', '==', user.uid));
  const unsubNotes = onSnapshot(
    notesQ,
    (snap) => {
      const list = [];
      snap.forEach((d) => list.push({ id: d.id, ...d.data() }));
      list.sort((a, b) => String(b.updatedAt || '').localeCompare(String(a.updatedAt || '')));
      state.notes = list;
      if (state.activeTab === 'notes' || state.activeTab === 'analysis') renderMain();
      renderSidebarCounts();
    },
    (err) => {
      try {
        handleFirestoreError(err, OperationType.LIST, 'research_notes');
      } catch (e) {
        setBanner('error', e.message);
      }
    }
  );

  const chQ = query(collection(db, 'channel_overrides'), where('ownerId', '==', user.uid));
  const unsubCh = onSnapshot(
    chQ,
    (snap) => {
      state.channelOverrides.clear();
      snap.forEach((d) => {
        const data = d.data();
        state.channelOverrides.set(`${data.trackId}::${data.channelKey}`, { id: d.id, ...data });
      });
      if (state.activeTab === 'channels') renderMain();
    },
    (err) => {
      try {
        handleFirestoreError(err, OperationType.LIST, 'channel_overrides');
      } catch (e) {
        setBanner('error', e.message);
      }
    }
  );

  const setQ = query(collection(db, 'track_settings'), where('ownerId', '==', user.uid));
  const unsubSet = onSnapshot(
    setQ,
    (snap) => {
      state.trackSettings.clear();
      snap.forEach((d) => {
        const data = d.data();
        state.trackSettings.set(data.trackId, { id: d.id, ...data });
      });
      if (state.activeTab === 'settings') renderMain();
    },
    (err) => {
      try {
        handleFirestoreError(err, OperationType.LIST, 'track_settings');
      } catch (e) {
        setBanner('error', e.message);
      }
    }
  );

  state.unsubs = [unsubNotes, unsubCh, unsubSet];
}

async function fetchTracks() {
  const res = await fetch('/api/tracks');
  if (!res.ok) throw new Error('Failed to load tracks');
  const data = await res.json();
  state.tracks = data.tracks || [];
  if (!state.activeTrackId && state.tracks.length > 0) {
    const withReport = state.tracks.find((t) => t.hasReport) || state.tracks[0];
    state.activeTrackId = withReport.trackId;
  }
}

async function selectTrack(trackId) {
  state.activeTrackId = trackId;
  state.trackDetail = null;
  state.videoSearch = '';
  state.videoChannelFilter = 'all';
  state.videoDurationFilter = 'all';
  render();
  const res = await fetch(`/api/tracks/${encodeURIComponent(trackId)}`);
  if (res.ok) {
    state.trackDetail = await res.json();
  }
  render();
}

function splitReportSections(md) {
  if (!md) return { overview: '', gaps: '', hooks: '', full: '' };
  const parts = md.split(/\n(?=##\s+)/);
  const overview = [];
  const gaps = [];
  const hooks = [];
  for (const part of parts) {
    const firstLine = (part.split('\n')[0] || '').toLowerCase();
    if (firstLine.includes('gap') || firstLine.includes('winning') || firstLine.includes('action plan')) {
      gaps.push(part);
    } else if (firstLine.includes('short') || firstLine.includes('hook')) {
      hooks.push(part);
    } else {
      overview.push(part);
    }
  }
  return {
    overview: overview.join('\n\n'),
    gaps: gaps.join('\n\n'),
    hooks: hooks.join('\n\n'),
    full: md,
  };
}

function renderAuthBar() {
  const el = document.getElementById('auth-controls');
  if (!el) return;
  if (state.user) {
    el.innerHTML = `
      <span class="user-email">${esc(state.user.email || state.user.displayName || 'Signed in')}</span>
      <button id="btn-signout" class="btn btn-secondary">Sign out</button>
    `;
    document.getElementById('btn-signout')?.addEventListener('click', async () => {
      await signOutUser();
      setBanner('info', 'Signed out.');
    });
  } else {
    el.innerHTML = `<button id="btn-signin" class="btn btn-primary">Sign in with Google</button>`;
    document.getElementById('btn-signin')?.addEventListener('click', () => {
      ensureSignedIn();
    });
  }
}

function renderSidebarCounts() {
  const listEl = document.getElementById('track-list');
  if (!listEl) return;
  listEl.innerHTML = state.tracks
    .map((t) => {
      const active = t.trackId === state.activeTrackId ? 'active' : '';
      const noteCount = state.notes.filter((n) => n.trackId === t.trackId && n.status !== 'archived').length;
      const meta = t.stats ? `${t.stats.videos} vids · ${fmtNum(t.stats.comments_total)} comments` : 'Not collected yet';
      return `
        <button class="track-item ${active}" data-track="${esc(t.trackId)}">
          <div class="track-item-head">
            <span class="track-name">${esc(fmtTrackName(t.trackId))}</span>
            ${noteCount > 0 ? `<span class="pill">${noteCount}</span>` : ''}
          </div>
          <div class="track-meta">${esc(meta)}</div>
        </button>
      `;
    })
    .join('');

  listEl.querySelectorAll('.track-item').forEach((btn) => {
    btn.addEventListener('click', () => selectTrack(btn.dataset.track));
  });
}

async function fetchPapers() {
  try {
    const res = await fetch('/api/papers');
    if (res.ok) {
      state.papersData = await res.json();
    }
  } catch {
    // keep null
  }
}

function renderTabs() {
  const tabs = [
    { id: 'analysis', label: 'Analysis' },
    { id: 'seo', label: 'SEO & Gaps' },
    { id: 'papers', label: 'Papers' },
    { id: 'notes', label: 'My Notes' },
    { id: 'channels', label: 'Channels' },
    { id: 'settings', label: 'Settings' },
  ];
  const el = document.getElementById('tabs');
  if (!el) return;
  el.setAttribute('role', 'tablist');
  el.setAttribute('aria-label', 'Workspace sections');
  el.innerHTML = tabs
    .map(
      (t) =>
        `<button type="button" role="tab" aria-selected="${state.activeTab === t.id ? 'true' : 'false'}" class="tab ${state.activeTab === t.id ? 'active' : ''}" data-tab="${t.id}">${t.label}</button>`
    )
    .join('');
  el.querySelectorAll('.tab').forEach((btn) => {
    btn.addEventListener('click', async () => {
      state.activeTab = btn.dataset.tab;
      renderTabs();
      if (state.activeTab === 'papers' && !state.papersData) {
        renderMain();
        await fetchPapers();
      }
      renderMain();
    });
  });
}

function renderVideosExplorer(detail) {
  const allVideos = detail.topVideos || [];
  const channels = [...new Set(allVideos.map((v) => v.channelTitle).filter(Boolean))].sort();
  const q = state.videoSearch.trim().toLowerCase();

  const filtered = allVideos
    .filter((v) => {
      if (state.videoChannelFilter !== 'all' && v.channelTitle !== state.videoChannelFilter) return false;
      if (state.videoDurationFilter === 'under30' && v.durationSec >= 1800) return false;
      if (state.videoDurationFilter === '30to60' && (v.durationSec < 1800 || v.durationSec >= 3600)) return false;
      if (state.videoDurationFilter === '1to2h' && (v.durationSec < 3600 || v.durationSec >= 7200)) return false;
      if (state.videoDurationFilter === 'over2h' && v.durationSec < 7200) return false;
      if (q && !`${v.title} ${v.channelTitle}`.toLowerCase().includes(q)) return false;
      return true;
    })
    .sort((a, b) => {
      if (state.videoSort === 'views_per_day') return (b.viewsPerDay || 0) - (a.viewsPerDay || 0);
      if (state.videoSort === 'duration') return (b.durationSec || 0) - (a.durationSec || 0);
      if (state.videoSort === 'likes') return (b.likeCount || 0) - (a.likeCount || 0);
      return (b.viewCount || 0) - (a.viewCount || 0);
    });

  return `
    <div class="card">
      <div class="filter-bar">
        <input id="vid-search" type="search" placeholder="Filter by chapter or title..." value="${esc(state.videoSearch)}" />
        <select id="vid-channel">
          <option value="all">All channels (${channels.length})</option>
          ${channels.map((c) => `<option value="${esc(c)}" ${state.videoChannelFilter === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}
        </select>
        <select id="vid-duration">
          <option value="all" ${state.videoDurationFilter === 'all' ? 'selected' : ''}>Any duration</option>
          <option value="under30" ${state.videoDurationFilter === 'under30' ? 'selected' : ''}>&lt; 30 min</option>
          <option value="30to60" ${state.videoDurationFilter === '30to60' ? 'selected' : ''}>30m – 1h</option>
          <option value="1to2h" ${state.videoDurationFilter === '1to2h' ? 'selected' : ''}>1h – 2h</option>
          <option value="over2h" ${state.videoDurationFilter === 'over2h' ? 'selected' : ''}>&gt; 2h</option>
        </select>
        <select id="vid-sort">
          <option value="views" ${state.videoSort === 'views' ? 'selected' : ''}>Sort: Views</option>
          <option value="views_per_day" ${state.videoSort === 'views_per_day' ? 'selected' : ''}>Sort: Views/day</option>
          <option value="likes" ${state.videoSort === 'likes' ? 'selected' : ''}>Sort: Likes</option>
          <option value="duration" ${state.videoSort === 'duration' ? 'selected' : ''}>Sort: Duration</option>
        </select>
      </div>
      <p class="muted small mt-12">Showing ${filtered.length} of ${allVideos.length} videos</p>
      <div class="table-wrap mt-12">
        <table>
          <thead>
            <tr><th>Channel</th><th>Title</th><th>Duration</th><th>Views</th><th>Views/day</th><th>Likes</th><th>Chapters</th></tr>
          </thead>
          <tbody>
            ${
              filtered.length === 0
                ? '<tr><td colspan="7" class="muted">No videos match these filters.</td></tr>'
                : filtered
                    .map(
                      (v) => `
                  <tr>
                    <td>${esc(v.channelTitle)}</td>
                    <td>
                      <a href="https://www.youtube.com/watch?v=${esc(v.videoId)}" target="_blank" rel="noopener noreferrer">${esc(v.title)}</a>
                      ${(v.chapterSlugs || []).length ? `<div class="muted small">${(v.chapterSlugs || []).map((s) => `<span class="tag">${esc(s.replace(/_/g, ' '))}</span>`).join(' ')}</div>` : ''}
                    </td>
                    <td>${fmtMin(v.durationSec)}</td>
                    <td>${fmtNum(v.viewCount)}</td>
                    <td>${v.viewsPerDay != null ? fmtNum(Math.round(v.viewsPerDay)) : '—'}</td>
                    <td>${fmtNum(v.likeCount)}</td>
                    <td>${v.chapterCount}</td>
                  </tr>
                `
                    )
                    .join('')
            }
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderSubtagCard(detail) {
  const sb = detail.subtagBreakdown;
  if (!sb || !sb.subtags) return '';
  const entries = Object.entries(sb.subtags).filter(([, count]) => count > 0);
  if (entries.length === 0) return '';
  return `
    <div class="card mb-16">
      <h3>Student Request Sub-Tags (${fmtNum(sb.total_request_comments || 0)} request comments)</h3>
      <div class="stats-grid mt-12">
        ${entries
          .map(
            ([tag, count]) => `
          <div class="stat-card">
            <div class="stat-val">${count}</div>
            <div class="stat-lbl">${esc(tag.replace(/_/g, ' '))}</div>
          </div>
        `
          )
          .join('')}
      </div>
    </div>
  `;
}

function renderChaptersCoverage(detail) {
  const cov = detail.chapterCoverage;
  if (!cov || !Array.isArray(cov.chapters) || cov.chapters.length === 0) {
    return '<div class="card"><p class="muted">No chapter coverage data exported yet. Run <code>python -m src.chapter_tagger --track ' + esc(detail.trackId) + '</code> and re-export.</p></div>';
  }
  const summary = `
    <div class="stats-grid">
      <div class="stat-card"><div class="stat-val">${cov.chapters.length}</div><div class="stat-lbl">Chapters Tagged</div></div>
      <div class="stat-card"><div class="stat-val">${cov.mapped_videos}/${cov.total_videos}</div><div class="stat-lbl">Videos Mapped</div></div>
      <div class="stat-card"><div class="stat-val">${cov.unmapped_videos}</div><div class="stat-lbl">Unmapped</div></div>
      <div class="stat-card"><div class="stat-val">${cov.multi_chapter_videos}</div><div class="stat-lbl">Multi-Chapter</div></div>
    </div>
  `;
  const rowsHtml = cov.chapters
    .map((ch) => {
      const topTags = Object.entries(ch.top_subtags || {})
        .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${v}`)
        .join(', ');
      return `
        <tr>
          <td><strong>${esc(ch.chapter_slug.replace(/_/g, ' '))}</strong><div class="muted small">${esc((ch.editions || []).join(', '))}</div></td>
          <td>${ch.videos}</td>
          <td>${ch.captions_ok}/${ch.videos}</td>
          <td>${fmtNum(ch.total_views)}</td>
          <td>${ch.avg_views_per_day != null ? fmtNum(Math.round(ch.avg_views_per_day)) : '—'}</td>
          <td>${ch.request_comments}</td>
          <td class="small muted">${esc(topTags || '—')}</td>
        </tr>
      `;
    })
    .join('');

  return `
    ${summary}
    <div class="card mt-16">
      <h3>Chapter-Wise Coverage &amp; Demand</h3>
      <div class="table-wrap mt-12">
        <table>
          <thead>
            <tr><th>Chapter</th><th>Videos</th><th>Captions OK</th><th>Total Views</th><th>Avg Views/day</th><th>Requests</th><th>Top Sub-Tags</th></tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>
      </div>
    </div>
  `;
}

function renderKeywordsExplorer(detail) {
  const ac = detail.autocomplete;
  if (!ac || !ac.chapters) {
    return '<div class="card"><p class="muted">No autocomplete keywords exported yet. Run <code>python -m src.autocomplete --track ' + esc(detail.trackId) + '</code>.</p></div>';
  }
  const chapters = Object.entries(ac.chapters);
  if (chapters.length === 0) {
    return '<div class="card"><p class="muted">Autocomplete file is empty for this track.</p></div>';
  }
  return `
    <div class="card">
      <h3>YouTube Search Autocomplete (${ac.seed_count || 0} seeds)</h3>
      <p class="muted small">Captured: ${esc(ac.fetched_at || 'unknown')}</p>
      <div class="mt-12">
        ${chapters
          .map(
            ([slug, suggestions]) => `
          <div class="mb-16">
            <h4>${esc(slug.replace(/_/g, ' '))} (${(suggestions || []).length})</h4>
            <div class="mt-8">
              ${(suggestions || []).map((s) => `<span class="tag">${esc(s)}</span>`).join(' ')}
            </div>
          </div>
        `
          )
          .join('')}
      </div>
    </div>
  `;
}

function renderQuestionsExplorer(detail) {
  const qr = detail.questionResearch;
  if (!qr) {
    return (
      '<div class="card"><p class="muted">No question &amp; book research exported yet. Run <code>python run_pipeline.py --track ' +
      esc(detail.trackId) +
      ' --stages questions,export</code>.</p></div>'
    );
  }
  const ov = qr.overview || {};
  const fmts = ov.formats || {};
  const books = qr.books_summary || [];
  const qtypes = qr.question_types_summary || [];
  const channels = qr.channel_matrix || [];
  const reqs = qr.evidence?.top_book_and_question_requests || [];

  const renderTable = (rows, heading) => `
    <div class="card" style="margin-bottom:16px">
      <h3 style="margin-top:0">${esc(heading)}</h3>
      <div style="overflow-x:auto">
        <table class="data-table" style="width:100%;border-collapse:collapse;font-size:13px">
          <thead>
            <tr>
              <th style="text-align:left;padding:6px 8px;border-bottom:1px solid #334155">Name</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Videos (L/M/S)</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Channels</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Views</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Student Reqs</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Search Hits</th>
              <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Gap Score</th>
            </tr>
          </thead>
          <tbody>
            ${rows
              .map((r) => {
                const f = r.supply_by_format || {};
                return `
                  <tr>
                    <td style="padding:6px 8px;border-bottom:1px solid #1e293b"><strong>${esc(r.label)}</strong></td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${r.supply_videos} <span class="muted">(${f.long || 0}/${f.micro || 0}/${f.short || 0})</span></td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${r.supply_channels}</td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${fmtNum(r.supply_views)}</td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${r.demand_requests} <span class="muted">(${fmtNum(r.demand_request_likes)} likes)</span></td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${r.autocomplete_hits}</td>
                    <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b"><strong>${Number(r.gap_score || 0).toFixed(1)}</strong></td>
                  </tr>
                `;
              })
              .join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;

  const reportHtml = detail.questionReportMd
    ? `<article class="prose" style="margin-bottom:16px">${marked.parse(detail.questionReportMd)}</article>`
    : '';

  const reqsHtml = reqs.length
    ? `
      <div class="card" style="margin-bottom:16px">
        <h3 style="margin-top:0">Top Student Book &amp; Question Requests (Comments)</h3>
        <ul style="padding-left:18px;margin:0;display:flex;flex-direction:column;gap:8px;font-size:13px">
          ${reqs
            .slice(0, 20)
            .map(
              (c) =>
                `<li><strong>[${fmtNum(c.like_count)} likes · ${esc(c.channel_title)}]</strong> <span class="muted">[${esc([...(c.books || []), ...(c.question_types || [])].join(', '))}]</span> ${esc(c.text)}</li>`
            )
            .join('')}
        </ul>
      </div>
    `
    : '';

  const channelHtml = channels.length
    ? `
      <div class="card">
        <h3 style="margin-top:0">Channel Coverage (${channels.length} channels)</h3>
        <div style="overflow-x:auto">
          <table class="data-table" style="width:100%;border-collapse:collapse;font-size:13px">
            <thead>
              <tr>
                <th style="text-align:left;padding:6px 8px;border-bottom:1px solid #334155">Channel</th>
                <th style="text-align:right;padding:6px 8px;border-bottom:1px solid #334155">Videos (L/M/S)</th>
                <th style="text-align:left;padding:6px 8px;border-bottom:1px solid #334155">Top Books</th>
                <th style="text-align:left;padding:6px 8px;border-bottom:1px solid #334155">Top Question Types</th>
              </tr>
            </thead>
            <tbody>
              ${channels
                .map((ch) => {
                  const f = ch.formats || {};
                  const tb = (ch.top_books || []).slice(0, 3).map((x) => `${x.label} (${x.videos})`).join(', ') || '—';
                  const tq = (ch.top_question_types || []).slice(0, 3).map((x) => `${x.label} (${x.videos})`).join(', ') || '—';
                  return `
                    <tr>
                      <td style="padding:6px 8px;border-bottom:1px solid #1e293b"><strong>${esc(ch.channel_title)}</strong></td>
                      <td style="text-align:right;padding:6px 8px;border-bottom:1px solid #1e293b">${ch.videos_total} <span class="muted">(${f.long || 0}/${f.micro || 0}/${f.short || 0})</span></td>
                      <td style="padding:6px 8px;border-bottom:1px solid #1e293b">${esc(tb)}</td>
                      <td style="padding:6px 8px;border-bottom:1px solid #1e293b">${esc(tq)}</td>
                    </tr>
                  `;
                })
                .join('')}
            </tbody>
          </table>
        </div>
      </div>
    `
    : '';

  return `
    <div class="card" style="margin-bottom:16px">
      <div class="stats-grid">
        <div class="stat-card"><div class="stat-val">${ov.channels_with_videos || 0}</div><div class="stat-lbl">Channels Scanned</div></div>
        <div class="stat-card"><div class="stat-val">${fmts.long || 0} / ${fmts.micro || 0} / ${fmts.short || 0}</div><div class="stat-lbl">Long / Micro / Shorts</div></div>
        <div class="stat-card"><div class="stat-val">${fmtNum(ov.comments_scanned || 0)}</div><div class="stat-lbl">Comments Mined</div></div>
        <div class="stat-card"><div class="stat-val">${books.length} / ${qtypes.length}</div><div class="stat-lbl">Books / Q-Types</div></div>
      </div>
    </div>
    ${reportHtml}
    ${renderTable(books, 'Reference Books: Platform Supply vs. Student Demand')}
    ${renderTable(qtypes, 'Question Types: Platform Supply vs. Student Demand')}
    ${reqsHtml}
    ${channelHtml}
  `;
}

function renderAnalysisTab(detail) {
  const stats = detail.stats;
  const statsHtml = stats
    ? `
      <div class="stats-grid">
        <div class="stat-card"><div class="stat-val">${stats.top_channels}</div><div class="stat-lbl">Top Channels</div></div>
        <div class="stat-card"><div class="stat-val">${stats.videos}</div><div class="stat-lbl">Videos</div></div>
        <div class="stat-card"><div class="stat-val">${fmtNum(stats.comments_total)}</div><div class="stat-lbl">Comments</div></div>
        <div class="stat-card"><div class="stat-val">${stats.transcripts_ok}/${stats.videos}</div><div class="stat-lbl">Transcripts</div></div>
      </div>
    `
    : '<p class="muted">No dataset collected for this track yet.</p>';

  const md = detail.reportMd || detail.summaryMd;
  const sections = splitReportSections(md);
  const qCount = detail.questionResearch?.books_summary?.length || 0;
  const subTabs = [
    { id: 'overview', label: 'Overview & Channels' },
    { id: 'questions', label: `Questions & Books${qCount ? ` (${qCount})` : ''}` },
    { id: 'chapters', label: `Chapters (${detail.chapterCoverage?.chapters?.length || 0})` },
    { id: 'gaps', label: 'Content Gaps' },
    { id: 'keywords', label: 'Keywords' },
    { id: 'hooks', label: 'Short Hooks' },
    { id: 'videos', label: `Videos (${(detail.topVideos || []).length})` },
    { id: 'full', label: 'Full Report' },
  ];

  const subTabsHtml = `
    <div class="subtabs">
      ${subTabs
        .map(
          (st) =>
            `<button class="subtab ${state.analysisSubTab === st.id ? 'active' : ''}" data-subtab="${st.id}">${esc(st.label)}</button>`
        )
        .join('')}
    </div>
  `;

  let bodyHtml = '';
  if (state.analysisSubTab === 'videos') {
    bodyHtml = renderVideosExplorer(detail);
  } else if (state.analysisSubTab === 'questions') {
    bodyHtml = renderQuestionsExplorer(detail);
  } else if (state.analysisSubTab === 'chapters') {
    bodyHtml = renderChaptersCoverage(detail);
  } else if (state.analysisSubTab === 'keywords') {
    bodyHtml = renderKeywordsExplorer(detail);
  } else if (state.analysisSubTab === 'gaps') {
    bodyHtml =
      renderSubtagCard(detail) +
      (sections.gaps
        ? `<article class="prose">${marked.parse(sections.gaps)}</article>`
        : '<div class="card"><p class="muted">No content gaps narrative yet.</p></div>');
  } else {
    const selectedMd =
      state.analysisSubTab === 'overview'
        ? sections.overview || md
        : state.analysisSubTab === 'hooks'
          ? sections.hooks
          : sections.full;
    bodyHtml = selectedMd
      ? `<article class="prose">${marked.parse(selectedMd)}</article>`
      : '<div class="card"><p class="muted">No section data available for this track yet.</p></div>';
  }

  return `${statsHtml}${subTabsHtml}${bodyHtml}`;
}

function renderNotesTab(detail) {
  const trackNotes = state.notes.filter((n) => n.trackId === detail.trackId);
  const authHint = state.user
    ? ''
    : '<p class="muted small">Sign in with Google when saving your first note so your notes persist across sessions.</p>';

  const listHtml =
    trackNotes.length === 0
      ? '<p class="muted">No notes for this track yet. Add your observations, priorities, or instructions below.</p>'
      : trackNotes
          .map(
            (n) => `
          <div class="note-card ${n.status === 'archived' ? 'note-archived' : ''}">
            <div class="note-head">
              <div>
                ${n.topic ? `<span class="tag">${esc(n.topic)}</span>` : ''}
                <span class="tag tag-status">${esc(n.status || 'open')}</span>
                <span class="muted small">${esc((n.updatedAt || '').slice(0, 16).replace('T', ' '))}</span>
              </div>
              <div class="note-actions">
                <button class="btn-xs" data-note-toggle="${esc(n.id)}" data-status="${esc(n.status || 'open')}">
                  ${n.status === 'reviewed' ? 'Reopen' : 'Mark Reviewed'}
                </button>
                <button class="btn-xs btn-danger" data-note-del="${esc(n.id)}">Delete</button>
              </div>
            </div>
            <p class="note-body">${esc(n.text)}</p>
          </div>
        `
          )
          .join('');

  return `
    <div class="card">
      <h3>Add a Research Note for ${esc(fmtTrackName(detail.trackId))}</h3>
      ${authHint}
      <form id="note-form" class="form-stack">
        <input id="note-topic" type="text" maxlength="120" placeholder="Optional chapter / topic (e.g. Triangles, Short hooks, Ganita Manjari)" />
        <textarea id="note-text" rows="4" maxlength="4000" required placeholder="Write your comment, idea, or instruction..."></textarea>
        <div>
          <button type="submit" class="btn btn-primary">Save Note</button>
        </div>
      </form>
    </div>
    <div class="mt-16">
      <h3>Saved Notes (${trackNotes.length})</h3>
      ${listHtml}
    </div>
  `;
}

function buildMergedChannels(detail) {
  const merged = [];
  const seenKeys = new Set();

  for (const ch of detail.channels || []) {
    const key = ch.channel_id || ch.handle || ch.title;
    seenKeys.add(key);
    const ov = state.channelOverrides.get(`${detail.trackId}::${key}`);
    if (ov?.removed) continue;
    merged.push({
      channelKey: key,
      title: ov?.title || ch.title || key,
      handle: ov?.handle || ch.handle || '',
      role: ch.role || 'similar',
      enabled: ov ? Boolean(ov.enabled) : Boolean(ch.defaultEnabled),
      source: ov?.source || 'discovered',
      subscribers: ch.subscriber_count || 0,
      score: ch.relevance_score || 0,
      hasOverride: Boolean(ov),
    });
  }

  for (const [, ov] of state.channelOverrides.entries()) {
    if (ov.trackId !== detail.trackId || ov.removed) continue;
    if (seenKeys.has(ov.channelKey)) continue;
    merged.push({
      channelKey: ov.channelKey,
      title: ov.title || ov.channelKey,
      handle: ov.handle || '',
      role: 'custom',
      enabled: Boolean(ov.enabled),
      source: 'custom',
      subscribers: 0,
      score: 0,
      hasOverride: true,
    });
  }

  merged.sort((a, b) => Number(b.enabled) - Number(a.enabled) || (b.score || 0) - (a.score || 0));
  return merged;
}

function renderChannelsTab(detail) {
  const rows = buildMergedChannels(detail);
  const enabledCount = rows.filter((r) => r.enabled).length;

  return `
    <div class="card">
      <h3>Add Channel to ${esc(fmtTrackName(detail.trackId))}</h3>
      <form id="add-channel-form" class="form-row">
        <input id="ch-title" type="text" maxlength="160" required placeholder="Channel name (e.g. Dear Sir)" />
        <input id="ch-handle" type="text" maxlength="120" required placeholder="@handle or Channel ID (e.g. @DearSir)" />
        <button type="submit" class="btn btn-primary">Add Channel</button>
      </form>
    </div>

    <div class="card mt-16">
      <div class="card-head">
        <h3>Tracked Channels (${enabledCount} enabled / ${rows.length} shown)</h3>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Status</th><th>Channel</th><th>Handle</th><th>Type</th><th>Action</th></tr>
          </thead>
          <tbody>
            ${rows
              .map(
                (r) => `
              <tr class="${r.enabled ? '' : 'row-muted'}">
                <td>
                  <button class="toggle-btn ${r.enabled ? 'on' : 'off'}"
                    data-ch-toggle="${esc(r.channelKey)}"
                    data-ch-title="${esc(r.title)}"
                    data-ch-handle="${esc(r.handle)}"
                    data-ch-source="${esc(r.source)}"
                    data-ch-enabled="${r.enabled ? '1' : '0'}">
                    ${r.enabled ? 'Enabled' : 'Disabled'}
                  </button>
                </td>
                <td>${esc(r.title)}</td>
                <td class="mono small">${esc(r.handle || r.channelKey)}</td>
                <td><span class="tag">${esc(r.role)}</span></td>
                <td>
                  <button class="btn-xs btn-danger"
                    data-ch-remove="${esc(r.channelKey)}"
                    data-ch-title="${esc(r.title)}"
                    data-ch-handle="${esc(r.handle)}"
                    data-ch-source="${esc(r.source)}">
                    Remove
                  </button>
                </td>
              </tr>
            `
              )
              .join('')}
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function renderSettingsTab(detail) {
  const saved = state.trackSettings.get(detail.trackId);
  const def = detail.defaultSettings || {};
  const videosPerChannel = saved?.videosPerChannel ?? def.videosPerChannel ?? 15;
  const topComments = saved?.topComments ?? def.topComments ?? 50;
  const minDurationSec = saved?.minDurationSec ?? def.minDurationSec ?? 300;
  const queries = saved?.queries ?? def.queries ?? [];

  return `
    <div class="card">
      <h3>Pipeline Settings — ${esc(fmtTrackName(detail.trackId))}</h3>
      <p class="muted small">
        ${saved ? `Custom settings saved (${esc((saved.updatedAt || '').slice(0, 16).replace('T', ' '))}).` : 'Showing default settings from config/tracks.yaml.'}
      </p>
      <form id="settings-form" class="form-stack mt-12">
        <div class="form-grid">
          <label>
            <span>Videos per channel</span>
            <input id="set-vpc" type="number" min="1" max="100" value="${Number(videosPerChannel)}" required />
          </label>
          <label>
            <span>Top comments per video</span>
            <input id="set-comments" type="number" min="10" max="200" value="${Number(topComments)}" required />
          </label>
          <label>
            <span>Min video duration (seconds)</span>
            <input id="set-mindur" type="number" min="60" max="7200" value="${Number(minDurationSec)}" required />
          </label>
        </div>
        <label>
          <span>Discovery search queries (one per line)</span>
          <textarea id="set-queries" rows="5" required>${esc(queries.join('\n'))}</textarea>
        </label>
        <div>
          <button type="submit" class="btn btn-primary">Save Settings</button>
        </div>
      </form>
    </div>
  `;
}

function attachMainHandlers(detail) {
  // Analysis sub-tabs & video filters
  document.querySelectorAll('[data-subtab]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.analysisSubTab = btn.dataset.subtab;
      renderMain();
    });
  });

  const vidSearch = document.getElementById('vid-search');
  if (vidSearch) {
    vidSearch.addEventListener('input', (e) => {
      state.videoSearch = e.target.value;
      const pos = e.target.selectionStart;
      renderMain();
      const nextInput = document.getElementById('vid-search');
      if (nextInput) {
        nextInput.focus();
        if (pos !== null) nextInput.setSelectionRange(pos, pos);
      }
    });
  }
  document.getElementById('vid-channel')?.addEventListener('change', (e) => {
    state.videoChannelFilter = e.target.value;
    renderMain();
  });
  document.getElementById('vid-duration')?.addEventListener('change', (e) => {
    state.videoDurationFilter = e.target.value;
    renderMain();
  });
  document.getElementById('vid-sort')?.addEventListener('change', (e) => {
    state.videoSort = e.target.value;
    renderMain();
  });

  // Notes handlers
  const noteForm = document.getElementById('note-form');
  if (noteForm) {
    noteForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const user = await ensureSignedIn();
      if (!user) return;
      const topic = document.getElementById('note-topic').value.trim();
      const text = document.getElementById('note-text').value.trim();
      if (!text) return;
      const now = new Date().toISOString();
      try {
        await addDoc(collection(db, 'research_notes'), {
          ownerId: user.uid,
          trackId: detail.trackId,
          topic,
          text,
          status: 'open',
          createdAt: now,
          updatedAt: now,
        });
        noteForm.reset();
        setBanner('ok', 'Note saved.');
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.CREATE, 'research_notes');
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  }

  document.querySelectorAll('[data-note-toggle]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const user = await ensureSignedIn();
      if (!user) return;
      const id = btn.dataset.noteToggle;
      const nextStatus = btn.dataset.status === 'reviewed' ? 'open' : 'reviewed';
      try {
        await updateDoc(doc(db, 'research_notes', id), {
          status: nextStatus,
          updatedAt: new Date().toISOString(),
        });
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.UPDATE, `research_notes/${id}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  });

  document.querySelectorAll('[data-note-del]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const user = await ensureSignedIn();
      if (!user) return;
      const id = btn.dataset.noteDel;
      try {
        await deleteDoc(doc(db, 'research_notes', id));
        setBanner('info', 'Note deleted.');
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.DELETE, `research_notes/${id}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  });

  // Channel handlers
  const addChForm = document.getElementById('add-channel-form');
  if (addChForm) {
    addChForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const user = await ensureSignedIn();
      if (!user) return;
      const title = document.getElementById('ch-title').value.trim();
      const handleRaw = document.getElementById('ch-handle').value.trim();
      if (!title || !handleRaw) return;
      const channelKey = handleRaw.replace(/[^a-zA-Z0-9_@-]/g, '');
      const docId = `${user.uid}_${detail.trackId}_${channelKey.replace(/[^a-zA-Z0-9_-]/g, '_')}`.slice(0, 120);
      try {
        await setDoc(doc(db, 'channel_overrides', docId), {
          ownerId: user.uid,
          trackId: detail.trackId,
          channelKey,
          title,
          handle: handleRaw.startsWith('@') || handleRaw.startsWith('UC') ? handleRaw : `@${handleRaw}`,
          enabled: true,
          removed: false,
          source: 'custom',
          updatedAt: new Date().toISOString(),
        });
        addChForm.reset();
        setBanner('ok', `Added channel ${title}.`);
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.WRITE, `channel_overrides/${docId}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  }

  document.querySelectorAll('[data-ch-toggle]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const user = await ensureSignedIn();
      if (!user) return;
      const channelKey = btn.dataset.chToggle;
      const nextEnabled = btn.dataset.chEnabled !== '1';
      const docId = `${user.uid}_${detail.trackId}_${channelKey.replace(/[^a-zA-Z0-9_-]/g, '_')}`.slice(0, 120);
      try {
        await setDoc(doc(db, 'channel_overrides', docId), {
          ownerId: user.uid,
          trackId: detail.trackId,
          channelKey,
          title: btn.dataset.chTitle || channelKey,
          handle: btn.dataset.chHandle || '',
          enabled: nextEnabled,
          removed: false,
          source: btn.dataset.chSource || 'discovered',
          updatedAt: new Date().toISOString(),
        });
        setBanner('ok', `${btn.dataset.chTitle}: ${nextEnabled ? 'Enabled' : 'Disabled'}`);
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.WRITE, `channel_overrides/${docId}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  });

  document.querySelectorAll('[data-ch-remove]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const user = await ensureSignedIn();
      if (!user) return;
      const channelKey = btn.dataset.chRemove;
      const docId = `${user.uid}_${detail.trackId}_${channelKey.replace(/[^a-zA-Z0-9_-]/g, '_')}`.slice(0, 120);
      try {
        await setDoc(doc(db, 'channel_overrides', docId), {
          ownerId: user.uid,
          trackId: detail.trackId,
          channelKey,
          title: btn.dataset.chTitle || channelKey,
          handle: btn.dataset.chHandle || '',
          enabled: false,
          removed: true,
          source: btn.dataset.chSource || 'discovered',
          updatedAt: new Date().toISOString(),
        });
        setBanner('info', `Removed ${btn.dataset.chTitle} from this track.`);
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.WRITE, `channel_overrides/${docId}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  });

  // Settings handler
  const settingsForm = document.getElementById('settings-form');
  if (settingsForm) {
    settingsForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const user = await ensureSignedIn();
      if (!user) return;
      const videosPerChannel = Number(document.getElementById('set-vpc').value);
      const topComments = Number(document.getElementById('set-comments').value);
      const minDurationSec = Number(document.getElementById('set-mindur').value);
      const queries = document
        .getElementById('set-queries')
        .value.split('\n')
        .map((q) => q.trim())
        .filter(Boolean)
        .slice(0, 20);
      const docId = `${user.uid}_${detail.trackId}`;
      try {
        await setDoc(doc(db, 'track_settings', docId), {
          ownerId: user.uid,
          trackId: detail.trackId,
          videosPerChannel,
          topComments,
          minDurationSec,
          queries,
          updatedAt: new Date().toISOString(),
        });
        setBanner('ok', 'Settings saved.');
      } catch (err) {
        try {
          handleFirestoreError(err, OperationType.WRITE, `track_settings/${docId}`);
        } catch (wrapped) {
          setBanner('error', wrapped.message);
        }
      }
    });
  }
}

function safeUrl(raw) {
  try {
    const parsed = new URL(String(raw || ''));
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') return parsed.href;
  } catch {
    // invalid URL
  }
  return '#';
}

function fmtLabel(val) {
  return String(val || 'unknown')
    .replace(/_/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function paperStatusBadge(status) {
  if (status === 'verified_checksum' || status === 'downloaded') {
    return `<span class="tag tag-ok">${esc(fmtLabel(status))}</span>`;
  }
  if (status === 'needs_review') {
    return `<span class="tag tag-warn">Needs Review</span>`;
  }
  return `<span class="tag tag-muted">${esc(fmtLabel(status))}</span>`;
}

function renderPapersTab() {
  if (!state.papersData) {
    return '<div class="card"><p class="muted">Loading past papers…</p></div>';
  }
  const {
    entries = [],
    blueprints = [],
    patterns = [],
    redrawSpecs = [],
    generatedBlueprints = [],
    driveFolderId,
    policy,
  } = state.papersData;
  const pairedCount = entries.filter((e) => e.paired_ms_url).length;
  const verifiedCount = blueprints.filter((b) => b.verification_status === 'verified_checksum').length;
  const driveCount = entries.filter((e) => e.drive_file_id).length;

  const q = state.paperSearch.trim().toLowerCase();
  const examTypes = [...new Set(entries.map((e) => e.exam_type).filter(Boolean))].sort();
  const classes = [...new Set(entries.map((e) => e.class).filter(Boolean))].sort((a, b) => a - b);

  const filteredEntries = entries.filter((e) => {
    if (state.paperClassFilter !== 'all' && String(e.class) !== state.paperClassFilter) return false;
    if (state.paperTypeFilter !== 'all' && e.exam_type !== state.paperTypeFilter) return false;
    if (state.paperStatusFilter === 'paired' && !e.paired_ms_url) return false;
    if (state.paperStatusFilter === 'drive' && !e.drive_file_id) return false;
    if (state.paperStatusFilter === 'downloaded' && e.status !== 'downloaded') return false;
    if (q) {
      const hay = `${e.label || ''} ${e.subject || ''} ${e.source_name || ''} ${e.academic_year || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const driveFolderLink = driveFolderId
    ? `<a class="btn-link small" href="${esc(safeUrl(`https://drive.google.com/drive/folders/${driveFolderId}`))}" target="_blank" rel="noopener noreferrer">Open Drive Folder ↗</a>`
    : '';

  const bpCards = blueprints.length
    ? blueprints
        .map((b) => {
          const arch = Object.entries(b.archetype_counts || {})
            .map(([k, v]) => `<span class="tag">${esc(fmtLabel(k))}: ${v}</span>`)
            .join('');
          const driveId = entries.find((e) => e.id === b.id)?.drive_file_id;
          return `
            <div class="bp-card">
              <div class="bp-head">
                <div>
                  <div class="bp-title">Class ${esc(b.class)} · ${esc(fmtLabel(b.subject))}</div>
                  <div class="small muted">${esc(b.academic_year)} · ${esc(fmtLabel(b.exam_type))}</div>
                </div>
                ${paperStatusBadge(b.verification_status)}
              </div>
              <div class="bp-meta">
                <strong>${esc(b.question_count)}</strong> Qs ·
                <strong>${esc(b.parsed_marks_sum)}/${esc(b.total_marks ?? '?')}</strong> marks ·
                Sections ${esc((b.sections || []).join(', ') || '—')} ·
                <strong>${esc(b.diagram_redraw_count)}</strong> redraw specs
              </div>
              <div>${arch}</div>
              <div class="bp-links">
                ${b.download_url ? `<a class="btn-link" href="${esc(safeUrl(b.download_url))}" target="_blank" rel="noopener noreferrer">Paper PDF ↗</a>` : ''}
                ${b.paired_ms_url ? `<a class="btn-link" href="${esc(safeUrl(b.paired_ms_url))}" target="_blank" rel="noopener noreferrer">Marking Scheme ↗</a>` : ''}
                ${driveId ? `<a class="btn-link" href="${esc(safeUrl(`https://drive.google.com/file/d/${driveId}/view`))}" target="_blank" rel="noopener noreferrer">Drive ↗</a>` : ''}
              </div>
            </div>
          `;
        })
        .join('')
    : '<p class="muted small">No parsed blueprints yet.</p>';

  const patternCards = patterns.length
    ? patterns
        .map((g) => {
          const archTags = (g.archetype_mix || [])
            .map((a) => `<span class="tag">${esc(fmtLabel(a.archetype))}: ${a.share_pct}% (${a.count})</span>`)
            .join('');
          const rows = (g.chapter_heatmap || [])
            .slice(0, 15)
            .map(
              (c) => `
                <tr>
                  <td>${esc(c.title)}</td>
                  <td>${esc(c.question_count)}</td>
                  <td>${esc(c.marks)}</td>
                  <td>${esc(c.marks_share_pct)}%</td>
                  <td>${esc(c.redraw_count)}</td>
                </tr>
              `
            )
            .join('');
          const mapped = (g.total_questions_analyzed || 0) - (g.unmapped_questions || 0);
          return `
            <div class="card mt-12">
              <div class="bp-head">
                <div>
                  <div class="bp-title">Class ${esc(g.class)} · ${esc(fmtLabel(g.subject))} (${esc(fmtLabel(g.exam_type))})</div>
                  <div class="small muted">${esc(g.paper_count)} papers · Years: ${esc((g.years || []).join(', ') || '—')} · Avg ${esc(g.avg_question_count)} Qs / ${esc(g.avg_total_marks)} marks</div>
                </div>
                <span class="tag tag-ok">${esc(mapped)}/${esc(g.total_questions_analyzed)} tagged · 0 AI tokens</span>
              </div>
              <div style="margin-bottom:10px">${archTags}</div>
              ${
                rows
                  ? `<div class="table-wrap"><table><thead><tr><th>Chapter</th><th>Qs</th><th>Marks</th><th>Weight</th><th>Redraw Specs</th></tr></thead><tbody>${rows}</tbody></table></div>`
                  : '<p class="small muted">No chapter taxonomy available for this subject yet.</p>'
              }
            </div>
          `;
        })
        .join('')
    : '<div class="card"><p class="muted small">No pattern summaries generated yet.</p></div>';

  const manifestRows = filteredEntries
    .slice(0, 120)
    .map(
      (e) => `
        <tr>
          <td>Class ${esc(e.class)}</td>
          <td>${esc(fmtLabel(e.subject))}</td>
          <td>${esc(e.academic_year)}</td>
          <td>${esc(fmtLabel(e.exam_type))}</td>
          <td><span class="tag ${e.priority === 'high' ? 'tag-status' : 'tag-muted'}">${esc(e.priority)}</span></td>
          <td>${paperStatusBadge(e.status)}</td>
          <td>
            <a class="btn-link small" href="${esc(safeUrl(e.download_url))}" target="_blank" rel="noopener noreferrer">PDF</a>
            ${e.paired_ms_url ? ` · <a class="btn-link small" href="${esc(safeUrl(e.paired_ms_url))}" target="_blank" rel="noopener noreferrer">MS</a>` : ''}
            ${e.drive_file_id ? ` · <a class="btn-link small" href="${esc(safeUrl(`https://drive.google.com/file/d/${e.drive_file_id}/view`))}" target="_blank" rel="noopener noreferrer">Drive</a>` : ''}
          </td>
        </tr>
      `
    )
    .join('');

  const generatorCards = generatedBlueprints.length
    ? generatedBlueprints
        .map((t) => {
          const secTags = (t.sections || [])
            .map((s) => `<span class="tag">Sec ${esc(s.section)}: ${esc(s.question_count)}×${esc(s.marks_each)}m</span>`)
            .join('');
          const archTags = (t.archetype_targets || [])
            .map((a) => `<span class="tag">${esc(fmtLabel(a.archetype))}: ${esc(a.target_questions)}</span>`)
            .join('');
          const chRows = (t.chapter_mark_targets || [])
            .map((c) => `<tr><td>${esc(c.title)}</td><td>${esc(c.target_marks)} marks</td></tr>`)
            .join('');
          return `
            <div class="card mt-12">
              <div class="bp-head">
                <div>
                  <div class="bp-title">Original Blueprint · Class ${esc(t.class)} ${esc(fmtLabel(t.subject))} (${esc(fmtLabel(t.exam_type))})</div>
                  <div class="small muted">${esc(t.target_questions)} Qs · ${esc(t.target_marks)} marks · ${esc(t.recommended_original_diagrams)} original diagrams · Based on ${esc(t.based_on_paper_count)} papers</div>
                </div>
                <span class="tag tag-ok">Original slots only</span>
              </div>
              <div style="margin-bottom:8px">${secTags}</div>
              <div style="margin-bottom:10px">${archTags}</div>
              ${chRows ? `<div class="table-wrap"><table><thead><tr><th>Chapter</th><th>Target Marks</th></tr></thead><tbody>${chRows}</tbody></table></div>` : ''}
            </div>
          `;
        })
        .join('')
    : '<div class="card"><p class="muted small">No generated practice blueprints yet.</p></div>';

  const redrawRows = redrawSpecs
    .slice(0, 120)
    .map(
      (s) => `
        <tr>
          <td>Class ${esc(s.class)} · ${esc(fmtLabel(s.subject))}</td>
          <td>${esc(s.academic_year || '—')} · Q${esc(s.q_num)}</td>
          <td>${esc(fmtLabel(s.chapter_slug || 'unmapped'))}</td>
          <td>${(s.diagram_types || []).map((d) => `<span class="tag">${esc(fmtLabel(d))}</span>`).join(' ')}</td>
          <td><span class="tag tag-muted">${esc(fmtLabel(s.status || 'pending_original_svg'))}</span></td>
          <td>${s.source_url ? `<a class="btn-link small" href="${esc(safeUrl(s.source_url))}" target="_blank" rel="noopener noreferrer">Ref PDF ↗</a>` : '—'}</td>
        </tr>
      `
    )
    .join('');

  const generatorAndRedrawView = `
    ${generatorCards}
    <div class="card mt-12">
      <div class="bp-head">
        <div>
          <div class="bp-title">Diagram Redraw Queue (${redrawSpecs.length})</div>
          <div class="small muted">Structured redraw specs only — no source PDF images extracted or cropped.</div>
        </div>
        <span class="tag tag-ok">redraw_spec_only</span>
      </div>
      <p class="small muted mt-12">Showing ${Math.min(redrawSpecs.length, 120)} of ${redrawSpecs.length} redraw specs</p>
      <div class="table-wrap mt-12">
        <table>
          <thead><tr><th>Subject</th><th>Paper / Q</th><th>Chapter</th><th>Types</th><th>Status</th><th>Source</th></tr></thead>
          <tbody>${redrawRows || '<tr><td colspan="6" class="muted">No redraw specs queued.</td></tr>'}</tbody>
        </table>
      </div>
    </div>
  `;

  const body =
    state.paperView === 'blueprints'
      ? `<div class="bp-grid">${bpCards}</div>`
      : state.paperView === 'patterns'
        ? patternCards
        : state.paperView === 'generator'
          ? generatorAndRedrawView
          : `
        <div class="card">
          <div class="filter-bar">
            <input id="paper-search" type="search" placeholder="Search subject, source, year…" value="${esc(state.paperSearch)}" />
            <select id="paper-class-filter">
              <option value="all" ${state.paperClassFilter === 'all' ? 'selected' : ''}>All classes</option>
              ${classes.map((c) => `<option value="${c}" ${state.paperClassFilter === String(c) ? 'selected' : ''}>Class ${c}</option>`).join('')}
            </select>
            <select id="paper-type-filter">
              <option value="all" ${state.paperTypeFilter === 'all' ? 'selected' : ''}>All exams</option>
              ${examTypes.map((t) => `<option value="${esc(t)}" ${state.paperTypeFilter === t ? 'selected' : ''}>${esc(fmtLabel(t))}</option>`).join('')}
            </select>
            <select id="paper-status-filter">
              <option value="all" ${state.paperStatusFilter === 'all' ? 'selected' : ''}>All items</option>
              <option value="paired" ${state.paperStatusFilter === 'paired' ? 'selected' : ''}>With MS</option>
              <option value="drive" ${state.paperStatusFilter === 'drive' ? 'selected' : ''}>In Drive</option>
              <option value="downloaded" ${state.paperStatusFilter === 'downloaded' ? 'selected' : ''}>Downloaded</option>
            </select>
          </div>
          <p class="small muted mt-12">Showing ${Math.min(filteredEntries.length, 120)} of ${filteredEntries.length} papers</p>
          <div class="table-wrap">
            <table>
              <thead>
                <tr><th>Class</th><th>Subject</th><th>Year</th><th>Exam</th><th>Priority</th><th>Status</th><th>Links</th></tr>
              </thead>
              <tbody>${manifestRows || '<tr><td colspan="7" class="muted">No papers match these filters.</td></tr>'}</tbody>
            </table>
          </div>
        </div>
      `;

  return `
    <div class="policy-row">
      <div class="subtabs" style="margin-bottom:0">
        <button class="subtab ${state.paperView === 'blueprints' ? 'active' : ''}" data-paper-view="blueprints">Parsed Blueprints (${blueprints.length})</button>
        <button class="subtab ${state.paperView === 'patterns' ? 'active' : ''}" data-paper-view="patterns">Patterns (${patterns.length})</button>
        <button class="subtab ${state.paperView === 'generator' ? 'active' : ''}" data-paper-view="generator">Generator &amp; Redraw (${redrawSpecs.length})</button>
        <button class="subtab ${state.paperView === 'all' ? 'active' : ''}" data-paper-view="all">All Papers (${entries.length})</button>
      </div>
      <div>
        <span class="tag tag-ok">No cropped images · ${esc(policy?.diagram_mode || 'redraw_spec_only')}</span>
        ${driveFolderLink}
      </div>
    </div>
    <div class="stats-grid">
      <div class="stat-card"><div class="stat-val">${entries.length}</div><div class="stat-lbl">Discovered PDFs</div></div>
      <div class="stat-card"><div class="stat-val">${pairedCount}</div><div class="stat-lbl">Official MS Paired</div></div>
      <div class="stat-card"><div class="stat-val">${verifiedCount}/${blueprints.length}</div><div class="stat-lbl">Verified Checksums</div></div>
      <div class="stat-card"><div class="stat-val">${driveCount}</div><div class="stat-lbl">Saved in Drive</div></div>
    </div>
    ${body}
  `;
}

let paperSearchTimer = null;

function attachPapersHandlers() {
  document.querySelectorAll('[data-paper-view]').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.paperView = btn.dataset.paperView;
      renderMain();
    });
  });
  const search = document.getElementById('paper-search');
  if (search) {
    search.addEventListener('input', (e) => {
      state.paperSearch = e.target.value;
      const pos = e.target.selectionStart;
      if (paperSearchTimer) clearTimeout(paperSearchTimer);
      paperSearchTimer = setTimeout(() => {
        renderMain();
        const next = document.getElementById('paper-search');
        if (next) {
          next.focus();
          if (typeof pos === 'number') next.setSelectionRange(pos, pos);
        }
      }, 150);
    });
  }
  const cls = document.getElementById('paper-class-filter');
  if (cls) {
    cls.addEventListener('change', (e) => {
      state.paperClassFilter = e.target.value;
      renderMain();
    });
  }
  const typ = document.getElementById('paper-type-filter');
  if (typ) {
    typ.addEventListener('change', (e) => {
      state.paperTypeFilter = e.target.value;
      renderMain();
    });
  }
  const st = document.getElementById('paper-status-filter');
  if (st) {
    st.addEventListener('change', (e) => {
      state.paperStatusFilter = e.target.value;
      renderMain();
    });
  }
}

let seoSearchTimer = null;

function safeHttpUrl(url) {
  const s = String(url || '').trim();
  return /^https?:\/\//i.test(s) ? s : '#';
}

function copyTextToClipboard(text, label) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard
      .writeText(text)
      .then(() => setBanner('ok', `Copied ${label} to clipboard.`))
      .catch(() => setBanner('info', `Clipboard blocked — copy manually from the snippet.`));
  } else {
    setBanner('info', `Clipboard unavailable in this browser context.`);
  }
}

function renderSeoGapsTab(detail) {
  const brief = detail.seoBrief;
  if (!brief) {
    return `
      <div class="card">
        <h3>SEO Brief &amp; Playlist Gaps</h3>
        <p class="muted">No <code>seo_brief.json</code> generated for <strong>${esc(fmtTrackName(detail.trackId))}</strong> yet.</p>
        <p class="small muted">Run <code>python3 -m src.seo_brief --sync-playlists --track ${esc(detail.trackId)}</code> to sync live playlists and build chapter gaps.</p>
      </div>
    `;
  }

  const snap = brief.channel_snapshot || {};
  const summary = brief.summary || {};
  const allChapters = Object.values(brief.chapters || {}).sort(
    (a, b) => (b.priority_score || 0) - (a.priority_score || 0) || (a.ncert_chapter_no || 999) - (b.ncert_chapter_no || 999)
  );
  const q = state.seoSearch.trim().toLowerCase();
  const filtered = allChapters.filter((ch) => {
    if (state.seoStatusFilter !== 'all' && ch.status !== state.seoStatusFilter) return false;
    if (q) {
      const hay = [
        ch.title,
        ch.slug,
        ...(ch.autocomplete_queries || []),
        ...(ch.recommended_additions || []).map((r) => r.label),
      ]
        .join(' ')
        .toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });

  const ghCmd = `gh api repos/dj13may91/yt-edu-research/contents/data/exports/${detail.trackId}/seo_brief.json --jq '.content' | base64 -d`;

  return `
    <div class="stats-grid">
      <div class="stat-card">
        <div class="stat-val">${summary.covered_chapters ?? 0} / ${summary.total_chapters ?? 0}</div>
        <div class="stat-lbl">Chapters Covered</div>
      </div>
      <div class="stat-card">
        <div class="stat-val">${summary.partial_chapters ?? 0}</div>
        <div class="stat-lbl">Partial (Needs Formats)</div>
      </div>
      <div class="stat-card">
        <div class="stat-val">${summary.missing_chapters ?? 0}</div>
        <div class="stat-lbl">Missing Playlists</div>
      </div>
      <div class="stat-card">
        <div class="stat-val">${summary.total_recommended_additions ?? 0}</div>
        <div class="stat-lbl">Recommended Additions</div>
      </div>
    </div>

    <div class="card">
      <div class="policy-row">
        <div>
          <h3 style="margin:0 0 4px;">Frame Sutra Playlist Sync &amp; SEO Bridge</h3>
          <p class="small muted" style="margin:0;">
            Channel: <strong>${esc(snap.channel_title || 'Frame Sutra')}</strong> (${esc(snap.channel_handle || '@framesutrastudy')})
            · <strong>${snap.matched_playlist_count ?? 0}</strong> matched playlists
            · <strong>${snap.matched_video_count ?? 0}</strong> videos
            ${snap.visibility_scope === 'public_only' ? '· <span class="tag tag-muted">Public playlists only</span>' : ''}
            ${snap.synced_at ? `· Synced ${esc(String(snap.synced_at).slice(0, 10))}` : ''}
          </p>
        </div>
        <button type="button" id="btn-copy-gh-cmd" class="btn btn-secondary">Copy SEO Skill Pull Command</button>
      </div>
      <div class="seo-cmd-box">
        <code class="mono">${esc(ghCmd)}</code>
      </div>
    </div>

    <div class="card mt-16">
      <div class="filter-bar">
        <input id="seo-search" type="search" placeholder="Search chapter, query, or gap..." value="${esc(state.seoSearch)}" />
        <select id="seo-status-filter" aria-label="Filter by playlist coverage status">
          <option value="all" ${state.seoStatusFilter === 'all' ? 'selected' : ''}>All chapters (${allChapters.length})</option>
          <option value="missing" ${state.seoStatusFilter === 'missing' ? 'selected' : ''}>Missing public playlist (${summary.missing_chapters ?? 0})</option>
          <option value="partial" ${state.seoStatusFilter === 'partial' ? 'selected' : ''}>Partial / expand (${summary.partial_chapters ?? 0})</option>
          <option value="covered" ${state.seoStatusFilter === 'covered' ? 'selected' : ''}>Covered (${summary.covered_chapters ?? 0})</option>
          ${(summary.unknown_chapters ?? 0) > 0 ? `<option value="unknown" ${state.seoStatusFilter === 'unknown' ? 'selected' : ''}>Fetch incomplete (${summary.unknown_chapters})</option>` : ''}
        </select>
      </div>

      <p class="muted small mt-12">Showing ${filtered.length} of ${allChapters.length} chapters (sorted by Priority Score)</p>

      <div tabindex="0" role="region" aria-label="Playlist Gaps and SEO Brief" class="seo-table-wrap table-wrap mt-12">
        <table>
          <thead>
            <tr>
              <th scope="col">Chapter &amp; Priority</th>
              <th scope="col">Current FS Playlists</th>
              <th scope="col">Missing / Recommended to Add</th>
              <th scope="col">SEO Keywords, Tags &amp; Demand</th>
            </tr>
          </thead>
          <tbody>
            ${
              filtered.length === 0
                ? '<tr><td colspan="4" class="muted">No chapters match these filters.</td></tr>'
                : filtered
                    .map((ch) => {
                      const statusBadge =
                        ch.status === 'covered'
                          ? '<span class="tag tag-ok">Covered</span>'
                          : ch.status === 'partial'
                            ? '<span class="tag tag-warn">Partial</span>'
                            : ch.status === 'unknown'
                              ? '<span class="tag tag-muted">Fetch Incomplete</span>'
                              : '<span class="tag tag-danger">Missing (Public)</span>';
                      const checkKey = `${detail.trackId}::${ch.slug}`;
                      const isPlanned = Boolean(state.seoChecklist[checkKey]);
                      const playlists = ch.fs_coverage?.playlists || [];
                      const recs = ch.recommended_additions || [];
                      const queries = (ch.autocomplete_queries || []).slice(0, 4);
                      const qTypes = (ch.top_question_types || []).slice(0, 3);
                      const exam = ch.exam_weightage;

                      return `
                        <tr>
                          <th scope="row">
                            <div>${ch.ncert_chapter_no ? `Ch ${esc(ch.ncert_chapter_no)}: ` : ''}${esc(ch.title)}</div>
                            <div class="mt-12" style="margin-top:6px;">
                              ${statusBadge}
                              <span class="tag">Priority ${esc(ch.priority_score)}/100</span>
                            </div>
                            <div class="seo-actions">
                              <button type="button" class="toggle-btn ${isPlanned ? 'on' : 'off'} btn-seo-plan" data-slug="${esc(ch.slug)}">
                                ${isPlanned ? 'Queued / Planned' : 'Mark Planned'}
                              </button>
                            </div>
                          </th>
                          <td data-label="Current FS Playlists">
                            ${
                              playlists.length === 0
                                ? '<span class="muted small">Not in any public Frame Sutra playlist yet</span>'
                                : playlists
                                    .map(
                                      (p) => `
                                    <div class="small" style="margin-bottom:6px;">
                                      <a href="${esc(safeHttpUrl(p.url))}" target="_blank" rel="noopener noreferrer">${esc(p.title)}</a>
                                      <div class="muted">${p.fetch_status && p.fetch_status !== 'ok' ? `Fetch ${esc(p.fetch_status)} (re-sync)` : `${esc(p.video_count ?? 0)} videos`}${p.is_shorts_playlist ? ' · Shorts' : ''}</div>
                                    </div>
                                  `
                                    )
                                    .join('')
                            }
                          </td>
                          <td data-label="Missing / Recommended to Add">
                            ${
                              recs.length === 0
                                ? '<span class="tag tag-ok">All core formats present</span>'
                                : `<ul class="seo-rec-list">${recs
                                    .map(
                                      (r) => `
                                    <li class="seo-rec-item">
                                      <span class="tag ${r.priority === 'high' ? 'tag-danger' : 'tag-status'}">${esc(r.priority)}</span>
                                      <strong>${esc(r.label)}</strong>
                                      <div class="muted">${esc(r.reason)}</div>
                                    </li>
                                  `
                                    )
                                    .join('')}</ul>`
                            }
                            ${
                              (ch.uncovered_queries || []).length
                                ? `<div class="small muted" style="margin-top:8px;"><strong>Uncovered search queries:</strong> ${ch.uncovered_queries
                                    .slice(0, 3)
                                    .map((uq) => `<code>${esc(uq)}</code>`)
                                    .join(', ')}</div>`
                                : ''
                            }
                          </td>
                          <td data-label="SEO Keywords, Tags & Demand">
                            ${
                              exam
                                ? `<div class="small" style="margin-bottom:6px;"><span class="tag tag-warn">Exam: ${esc(exam.marks_share_pct)}% marks (${esc(exam.question_count)} Qs)</span></div>`
                                : ''
                            }
                            ${
                              qTypes.length
                                ? `<div class="small" style="margin-bottom:6px;">${qTypes
                                    .map((qt) => `<span class="tag">${esc(qt.label)} (${esc(qt.count)})</span>`)
                                    .join(' ')}</div>`
                                : ''
                            }
                            ${
                              queries.length
                                ? `<div class="small muted" style="margin-bottom:6px;"><strong>Top queries:</strong> ${queries.map((x) => esc(x)).join(' · ')}</div>`
                                : '<div class="small muted">No autocomplete queries fetched yet.</div>'
                            }
                            <div class="seo-actions">
                              <button type="button" class="btn-xs btn-copy-tags" data-slug="${esc(ch.slug)}">Copy Tags (${(ch.seo_packaging_hints?.tag_seeds || []).length})</button>
                              <button type="button" class="btn-xs btn-copy-brief" data-slug="${esc(ch.slug)}">Copy Chapter JSON</button>
                            </div>
                          </td>
                        </tr>
                      `;
                    })
                    .join('')
            }
          </tbody>
        </table>
      </div>
    </div>
  `;
}

function attachSeoGapsHandlers(detail) {
  const brief = detail.seoBrief;
  if (!brief) return;

  const copyGhBtn = document.getElementById('btn-copy-gh-cmd');
  if (copyGhBtn) {
    copyGhBtn.addEventListener('click', () => {
      const cmd = `gh api repos/dj13may91/yt-edu-research/contents/data/exports/${detail.trackId}/seo_brief.json --jq '.content' | base64 -d`;
      copyTextToClipboard(cmd, 'SEO skill pull command');
    });
  }

  const search = document.getElementById('seo-search');
  if (search) {
    search.addEventListener('input', (e) => {
      state.seoSearch = e.target.value;
      const pos = e.target.selectionStart;
      if (seoSearchTimer) clearTimeout(seoSearchTimer);
      seoSearchTimer = setTimeout(() => {
        renderMain();
        const next = document.getElementById('seo-search');
        if (next) {
          next.focus();
          if (typeof pos === 'number') next.setSelectionRange(pos, pos);
        }
      }, 150);
    });
  }

  const statusSel = document.getElementById('seo-status-filter');
  if (statusSel) {
    statusSel.addEventListener('change', (e) => {
      state.seoStatusFilter = e.target.value;
      renderMain();
    });
  }

  document.querySelectorAll('.btn-seo-plan').forEach((btn) => {
    btn.addEventListener('click', () => {
      const slug = btn.dataset.slug;
      const key = `${detail.trackId}::${slug}`;
      if (state.seoChecklist[key]) {
        delete state.seoChecklist[key];
      } else {
        state.seoChecklist[key] = { plannedAt: new Date().toISOString() };
      }
      saveSeoChecklist(state.seoChecklist);
      renderMain();
    });
  });

  document.querySelectorAll('.btn-copy-tags').forEach((btn) => {
    btn.addEventListener('click', () => {
      const ch = brief.chapters?.[btn.dataset.slug];
      const tags = ch?.seo_packaging_hints?.tag_seeds || [];
      copyTextToClipboard(tags.join(', '), `${ch?.title || 'chapter'} tags`);
    });
  });

  document.querySelectorAll('.btn-copy-brief').forEach((btn) => {
    btn.addEventListener('click', () => {
      const ch = brief.chapters?.[btn.dataset.slug];
      if (!ch) return;
      copyTextToClipboard(JSON.stringify(ch, null, 2), `${ch.title} SEO JSON`);
    });
  });
}

function renderMain() {
  const el = document.getElementById('main-content');
  if (!el) return;
  if (state.activeTab === 'papers') {
    el.innerHTML = renderPapersTab();
    attachPapersHandlers();
    return;
  }
  if (!state.trackDetail) {
    el.innerHTML = '<div class="card"><p class="muted">Loading track data…</p></div>';
    return;
  }
  const detail = state.trackDetail;
  if (state.activeTab === 'analysis') el.innerHTML = renderAnalysisTab(detail);
  else if (state.activeTab === 'seo') {
    el.innerHTML = renderSeoGapsTab(detail);
    attachSeoGapsHandlers(detail);
    return;
  } else if (state.activeTab === 'notes') el.innerHTML = renderNotesTab(detail);
  else if (state.activeTab === 'channels') el.innerHTML = renderChannelsTab(detail);
  else if (state.activeTab === 'settings') el.innerHTML = renderSettingsTab(detail);
  attachMainHandlers(detail);
}

function render() {
  renderAuthBar();
  renderSidebarCounts();
  renderTabs();
  renderBanner();
  renderMain();
}

async function init() {
  onAuthStateChanged(auth, (user) => {
    state.user = user;
    renderAuthBar();
    startUserSubscriptions(user);
  });

  try {
    await fetchTracks();
    render();
    if (state.activeTrackId) {
      await selectTrack(state.activeTrackId);
    }
  } catch (err) {
    setBanner('error', `Failed to load research data: ${err?.message || String(err)}`);
  }
}

init();
