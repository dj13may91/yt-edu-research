import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import express from 'express';
import yaml from 'js-yaml';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const app = express();
app.use(express.json({ limit: '1mb' }));

const CONFIG_PATH = path.join(__dirname, 'config', 'tracks.yaml');
const EXPORTS_DIR = path.join(__dirname, 'data', 'exports');
const PUBLIC_DIR = path.join(__dirname, 'public');

function loadTracksConfig() {
  try {
    const raw = fs.readFileSync(CONFIG_PATH, 'utf8');
    const parsed = yaml.load(raw) || {};
    return parsed.tracks || {};
  } catch {
    return {};
  }
}

function readJsonSafe(filePath) {
  try {
    return JSON.parse(fs.readFileSync(filePath, 'utf8'));
  } catch {
    return null;
  }
}

function readTextSafe(filePath) {
  try {
    return fs.readFileSync(filePath, 'utf8');
  } catch {
    return '';
  }
}

app.get('/api/health', (_req, res) => {
  res.json({ ok: true });
});

app.get('/api/tracks', (_req, res) => {
  const tracksCfg = loadTracksConfig();
  const trackIds = Object.keys(tracksCfg);
  const items = trackIds.map((trackId) => {
    const cfg = tracksCfg[trackId] || {};
    const indexPath = path.join(EXPORTS_DIR, trackId, 'dataset_index.json');
    const reportPath = path.join(EXPORTS_DIR, trackId, 'analysis_report.md');
    const idx = readJsonSafe(indexPath);
    return {
      trackId,
      hasData: Boolean(idx),
      hasReport: fs.existsSync(reportPath),
      exportedAt: idx?.exported_at || null,
      stats: idx?.stats || null,
      defaultSettings: {
        videosPerChannel: Number(cfg.videos_per_channel || 15),
        topComments: Number(cfg.top_comments || 50),
        minDurationSec: Number(cfg.min_duration_sec || 300),
        queries: Array.isArray(cfg.queries) ? cfg.queries : [],
        seedChannels: Array.isArray(cfg.seed_channels) ? cfg.seed_channels : [],
        topChannels: Number(cfg.top_channels || 5),
      },
    };
  });
  res.json({ tracks: items });
});

app.get('/api/tracks/:trackId', (req, res) => {
  const trackId = String(req.params.trackId || '').replace(/[^a-z0-9_]/gi, '');
  const tracksCfg = loadTracksConfig();
  if (!trackId || !tracksCfg[trackId]) {
    return res.status(404).json({ error: 'Track not found' });
  }
  const cfg = tracksCfg[trackId];
  const trackDir = path.join(EXPORTS_DIR, trackId);
  const idx = readJsonSafe(path.join(trackDir, 'dataset_index.json'));
  const autocomplete = readJsonSafe(path.join(trackDir, 'autocomplete.json'));
  const questionResearch = readJsonSafe(path.join(trackDir, 'question_research.json'));
  const seoBrief = readJsonSafe(path.join(trackDir, 'seo_brief.json'));
  const studioFeedback = readJsonSafe(path.join(trackDir, 'studio_feedback.json'));
  const questionReportMd = readTextSafe(path.join(trackDir, 'question_analysis_report.md'));
  const reportMd = readTextSafe(path.join(trackDir, 'analysis_report.md'));
  const summaryMd = readTextSafe(path.join(trackDir, 'summary.md'));

  const topChannels = (idx?.top_channels || []).map((c) => ({
    ...c,
    role: 'top',
    defaultEnabled: true,
  }));
  const similarChannels = (idx?.similar_channels || []).map((c) => ({
    ...c,
    role: 'similar',
    defaultEnabled: false,
  }));

  res.json({
    trackId,
    exportedAt: idx?.exported_at || null,
    stats: idx?.stats || null,
    subtagBreakdown: idx?.subtag_breakdown || null,
    chapterCoverage: idx?.chapter_coverage || null,
    autocomplete: autocomplete || null,
    questionResearch: questionResearch || null,
    seoBrief: seoBrief || null,
    studioFeedback: studioFeedback || null,
    questionReportMd,
    reportMd,
    summaryMd,
    channels: [...topChannels, ...similarChannels],
    topVideos: (idx?.videos || []).slice(0, 250).map((v) => ({
      videoId: v.video_id,
      title: v.title,
      channelTitle: v.channel_title,
      durationSec: v.duration_sec,
      durationBucket: v.duration_bucket || null,
      formatBucket: v.format_bucket || null,
      viewCount: v.view_count,
      viewsPerDay: v.views_per_day ?? null,
      likeCount: v.like_count,
      titlePatterns: v.title_patterns || [],
      chapterSlugs: v.chapter_slugs || [],
      thumbnailUrl: v.thumbnail_url || `https://i.ytimg.com/vi/${v.video_id}/hqdefault.jpg`,
      commentBuckets: v.comment_buckets || {},
      chapterCount: v.transcript?.chapter_count || 0,
    })),
    defaultSettings: {
      videosPerChannel: Number(cfg.videos_per_channel || 15),
      topComments: Number(cfg.top_comments || 50),
      minDurationSec: Number(cfg.min_duration_sec || 300),
      queries: Array.isArray(cfg.queries) ? cfg.queries : [],
      seedChannels: Array.isArray(cfg.seed_channels) ? cfg.seed_channels : [],
      topChannels: Number(cfg.top_channels || 5),
      transcriptLangs: Array.isArray(cfg.transcript_langs) ? cfg.transcript_langs : ['en', 'hi'],
    },
  });
});

app.get('/api/tracks/:trackId/seo-brief', (req, res) => {
  const trackId = String(req.params.trackId || '').replace(/[^a-z0-9_]/gi, '');
  const tracksCfg = loadTracksConfig();
  if (!trackId || !tracksCfg[trackId]) {
    return res.status(404).json({ error: 'Track not found' });
  }
  const seoBrief = readJsonSafe(path.join(EXPORTS_DIR, trackId, 'seo_brief.json'));
  if (!seoBrief) {
    return res.status(404).json({ error: 'SEO brief not generated yet for this track' });
  }
  const chapterQuery = String(req.query.chapter || '').trim();
  if (chapterQuery) {
    const byNo = seoBrief.chapters_by_no || {};
    const chaptersMap = seoBrief.chapters || {};
    const slug = Object.hasOwn(byNo, chapterQuery) ? byNo[chapterQuery] : chapterQuery;
    const ch = Object.hasOwn(chaptersMap, slug) ? chaptersMap[slug] : null;
    if (!ch) {
      return res.status(404).json({ error: `Chapter '${chapterQuery}' not found in ${trackId}` });
    }
    return res.json({
      track_id: seoBrief.track_id,
      generated_at: seoBrief.generated_at,
      channel_snapshot: seoBrief.channel_snapshot,
      chapter: ch,
    });
  }
  res.json(seoBrief);
});

app.get('/api/papers', (_req, res) => {
  const papersDir = path.join(__dirname, 'data', 'papers');
  const manifest = readJsonSafe(path.join(papersDir, 'manifest.json')) || { entries: [] };
  const blueprints = readJsonSafe(path.join(papersDir, 'blueprints.json')) || { papers: [] };
  const patterns = readJsonSafe(path.join(papersDir, 'patterns.json')) || { groups: [] };
  const redraw = readJsonSafe(path.join(papersDir, 'redraw_specs.json')) || { specs: [] };
  const generated = readJsonSafe(path.join(papersDir, 'generated_blueprints.json')) || { templates: [] };
  res.json({
    updatedAt: manifest.updated_at || null,
    driveFolderId: manifest.drive_folder_id || null,
    policy: manifest.policy || { allow_cropped_images: false, diagram_mode: 'redraw_spec_only' },
    entries: Array.isArray(manifest.entries) ? manifest.entries : [],
    blueprints: Array.isArray(blueprints.papers) ? blueprints.papers : [],
    patterns: Array.isArray(patterns.groups) ? patterns.groups : [],
    redrawSpecs: Array.isArray(redraw.specs) ? redraw.specs : [],
    generatedBlueprints: Array.isArray(generated.templates) ? generated.templates : [],
  });
});

app.use(express.static(PUBLIC_DIR));
app.get('*', (_req, res) => {
  res.sendFile(path.join(PUBLIC_DIR, 'index.html'));
});

const port = Number(process.env.PORT || 8080);
const host = process.env.K_SERVICE ? '0.0.0.0' : '127.0.0.1';
app.listen(port, host, () => {
  console.log(`Researcher UI listening on http://localhost:${port}`);
});
