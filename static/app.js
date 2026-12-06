const state = {
  mode: "wrapped",
  universeTab: "u-overview",
  range: "wrapped_2026",
  year: "",
  month: "",
  startDate: "",
  endDate: "",
  tzOffset: -new Date().getTimezoneOffset(),
  albumSort: "plays",
  data: null,
  meta: null,
  slideIndex: 0,
  revealed: {
    artists: false,
    tracks: false,
    albums: false,
    genres: false,
  },
  selectedClockHour: null,
  charts: {},
  currentAudioTrack: null,
  diaryMonth: "",
  selectedDiaryDate: "",
};

const PALETTES = [
  ["#1db954", "#0f766e", "#07080d"], // 0 Opening: Electric green
  ["#22d3ee", "#6366f1", "#07080d"], // 1 First 2026 song
  ["#ec4899", "#8b5cf6", "#07080d"], // 2 Personality: Purple & magenta
  ["#1db954", "#22d3ee", "#07080d"], // 3 Top artist
  ["#8b5cf6", "#1db954", "#07080d"], // 4 Top 20 artists
  ["#ff5a1f", "#ec4899", "#07080d"], // 5 Top 20 tracks
  ["#f59e0b", "#ef4444", "#07080d"], // 6 Top 20 albums
  ["#a855f7", "#06b6d4", "#07080d"], // 7 Top 20 genres
  ["#38bdf8", "#8b5cf6", "#07080d"], // 8 24h clock
  ["#1db954", "#a855f7", "#07080d"], // 9 Evolution
  ["#ff5a1f", "#8b5cf6", "#07080d"], // 10 Unexpected discoveries
  ["#1db954", "#ec4899", "#07080d"], // 11 Final summary
];

const SLIDE_TITLES = [
  "01 · The Opening — Your Musical Year",
  "02 · First Note of 2026",
  "03 · Your Listening Personality",
  "04 · Your #1 Artist Spotlight",
  "05 · Top 20 Artists (Interactive)",
  "06 · Top 20 Tracks & Repeat Records",
  "07 · Top 20 Albums & Exploration",
  "08 · Genre Identity & Diversity",
  "09 · 24-Hour Listening Clock & Habits",
  "10 · Musical Evolution",
  "11 · Unexpected Discoveries",
  "12 · Final Musical Summary",
];

function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function fmtNum(n) {
  return new Intl.NumberFormat().format(n || 0);
}

function fmtHours(ms) {
  if (ms === null || ms === undefined) return "—";
  return `${(ms / 3600000).toFixed(1)} hrs`;
}

function fallbackAvatar(label, bg = "#1db954") {
  const ch = (label || "?").trim().charAt(0).toUpperCase() || "?";
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="${bg}"/><stop offset="100%" stop-color="#181b2e"/></linearGradient></defs><rect width="120" height="120" rx="20" fill="url(#g)"/><text x="50%" y="54%" dominant-baseline="middle" text-anchor="middle" fill="#fff" font-family="sans-serif" font-size="48" font-weight="700">${esc(ch)}</text></svg>`;
  return `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
}

function showToast(msg, duration = 3500) {
  const el = document.getElementById("toastBanner");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.add("hidden"), duration);
}

function buildQueryParams() {
  const q = new URLSearchParams();
  q.set("tz_offset", String(state.tzOffset));
  if (state.startDate || state.endDate) {
    q.set("range", "all");
    if (state.startDate) q.set("start_date", state.startDate);
    if (state.endDate) q.set("end_date", state.endDate);
  } else if (state.year) {
    q.set("range", "all");
    q.set("year", state.year);
    if (state.month) q.set("month", state.month);
  } else {
    q.set("range", state.range);
  }
  return q;
}

/* =========================================================
   FLUID MOTION DESIGN BACKGROUND
   ========================================================= */
class MotionEngine {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.t = 0;
    this.audioEnergy = 0;
    this.analyser = null;
    this.freqData = null;
    this.blobs = Array.from({ length: 5 }, (_, i) => ({
      x: Math.random(),
      y: Math.random(),
      r: 0.25 + Math.random() * 0.22,
      vx: (Math.random() - 0.5) * 0.0007,
      vy: (Math.random() - 0.5) * 0.0007,
      phase: i * 1.4,
    }));
    this.particles = Array.from({ length: 42 }, () => ({
      x: Math.random(),
      y: Math.random(),
      size: 1 + Math.random() * 2.2,
      speed: 0.0002 + Math.random() * 0.0006,
      alpha: 0.15 + Math.random() * 0.4,
    }));
    this.resize();
    window.addEventListener("resize", () => this.resize());
    this.loop();
  }

  resize() {
    this.canvas.width = window.innerWidth;
    this.canvas.height = window.innerHeight;
  }

  connectAudio(audioEl) {
    if (this.analyser) return;
    try {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      if (!AudioCtx) return;
      const ctx = new AudioCtx();
      const src = ctx.createMediaElementSource(audioEl);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 64;
      src.connect(analyser);
      analyser.connect(ctx.destination);
      this.audioCtx = ctx;
      this.analyser = analyser;
      this.freqData = new Uint8Array(analyser.frequencyBinCount);
    } catch {
      this.analyser = null;
    }
  }

  loop() {
    const { ctx, canvas } = this;
    const w = canvas.width;
    const h = canvas.height;
    this.t += 0.012;

    if (this.analyser && this.freqData) {
      this.analyser.getByteFrequencyData(this.freqData);
      let sum = 0;
      for (let i = 0; i < 10; i++) sum += this.freqData[i];
      this.audioEnergy = sum / (10 * 255);
    } else {
      const audioEl = document.getElementById("audioPlayer");
      this.audioEnergy = audioEl && !audioEl.paused ? 0.35 + 0.15 * Math.sin(this.t * 4) : 0.05;
    }

    const pal = state.mode === "wrapped"
      ? PALETTES[state.slideIndex % PALETTES.length]
      : ["#1db954", "#8b5cf6", "#07080d"];

    ctx.fillStyle = pal[2];
    ctx.fillRect(0, 0, w, h);

    this.blobs.forEach((b, idx) => {
      b.x += b.vx + Math.sin(this.t + b.phase) * 0.0005;
      b.y += b.vy + Math.cos(this.t * 0.8 + b.phase) * 0.0005;
      if (b.x < -0.1 || b.x > 1.1) b.vx *= -1;
      if (b.y < -0.1 || b.y > 1.1) b.vy *= -1;

      const cx = b.x * w;
      const cy = b.y * h;
      const radius = Math.max(w, h) * b.r * (1 + this.audioEnergy * 0.22);
      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, radius);
      const col = idx % 2 === 0 ? pal[0] : pal[1];
      grad.addColorStop(0, `${col}3a`);
      grad.addColorStop(0.55, `${col}14`);
      grad.addColorStop(1, "transparent");
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, radius, 0, Math.PI * 2);
      ctx.fill();
    });

    // Subtle floating motion particles
    this.particles.forEach((p) => {
      p.y -= p.speed * (1 + this.audioEnergy * 2.5);
      if (p.y < -0.02) {
        p.y = 1.02;
        p.x = Math.random();
      }
      ctx.fillStyle = `rgba(255, 255, 255, ${p.alpha * (0.6 + this.audioEnergy)})`;
      ctx.beginPath();
      ctx.arc(p.x * w, p.y * h, p.size, 0, Math.PI * 2);
      ctx.fill();
    });

    requestAnimationFrame(() => this.loop());
  }
}

const motion = new MotionEngine(document.getElementById("motionCanvas"));

/* =========================================================
   AUDIO PREVIEW & SPOTIFY PLAYER
   ========================================================= */
const audioEl = document.getElementById("audioPlayer");

function playTrack(trackObj) {
  if (!trackObj) return;
  state.currentAudioTrack = trackObj;
  const bar = document.getElementById("playerBar");
  bar.classList.remove("hidden");
  document.getElementById("playerArt").src = trackObj.album_image_url || trackObj.artist_image_url || fallbackAvatar(trackObj.track);
  document.getElementById("playerTitle").textContent = trackObj.track || "Unknown Track";
  document.getElementById("playerArtist").textContent = trackObj.artist || "Unknown Artist";

  const spLink = document.getElementById("playerSpotifyLink");
  const embedBtn = document.getElementById("playerEmbedBtn");
  if (trackObj.spotify_id) {
    spLink.href = `https://open.spotify.com/track/${trackObj.spotify_id}`;
    spLink.classList.remove("hidden");
    embedBtn.classList.remove("hidden");
    embedBtn.onclick = () => {
      document.getElementById("spotifyEmbedFrame").src = `https://open.spotify.com/embed/track/${trackObj.spotify_id}?utm_source=generator&theme=0`;
      document.getElementById("spotifyEmbedDrawer").classList.remove("hidden");
    };
  } else {
    spLink.classList.add("hidden");
    embedBtn.classList.add("hidden");
  }

  const toggleBtn = document.getElementById("playerToggleBtn");
  if (trackObj.preview_url) {
    motion.connectAudio(audioEl);
    if (motion.audioCtx && motion.audioCtx.state === "suspended") {
      motion.audioCtx.resume().catch(() => {});
    }
    audioEl.src = trackObj.preview_url;
    audioEl.play().then(() => {
      toggleBtn.textContent = "❚❚";
    }).catch(() => {
      toggleBtn.textContent = "▶";
    });
  } else if (trackObj.spotify_id) {
    toggleBtn.textContent = "▶";
    document.getElementById("spotifyEmbedFrame").src = `https://open.spotify.com/embed/track/${trackObj.spotify_id}?utm_source=generator&theme=0`;
    document.getElementById("spotifyEmbedDrawer").classList.remove("hidden");
    showToast("Opened Spotify Embed player for this track");
  } else {
    showToast("Click 'Enrich Art' in the top bar to fetch 30s audio previews for top tracks!");
  }
}

document.getElementById("playerToggleBtn").addEventListener("click", () => {
  if (!audioEl.src) return;
  if (audioEl.paused) {
    audioEl.play().catch(() => {});
    document.getElementById("playerToggleBtn").textContent = "❚❚";
  } else {
    audioEl.pause();
    document.getElementById("playerToggleBtn").textContent = "▶";
  }
});

document.getElementById("closeEmbedBtn").addEventListener("click", () => {
  document.getElementById("spotifyEmbedDrawer").classList.add("hidden");
  document.getElementById("spotifyEmbedFrame").src = "";
});

/* =========================================================
   DATA LOADING
   ========================================================= */
async function loadMeta() {
  const res = await fetch("/api/meta");
  if (!res.ok) return;
  state.meta = await res.json();
  document.getElementById("activeDbBadge").textContent = `${state.meta.active_db} (${fmtNum(state.meta.total_events)} plays)`;

  // Populate dynamic year options in global selector without hardcoding years
  const sel = document.getElementById("globalWindowSelect");
  const currentVal = sel.value;
  const fixedOptions = [
    `<option value="wrapped_2026">Since Dec 26, 2025</option>`,
    ...state.meta.available_years.map((y) => `<option value="year:${y}">Year ${y}</option>`),
    `<option value="all">All Time</option>`,
    `<option value="30d">Last 30 Days</option>`,
    `<option value="7d">Last 7 Days</option>`,
    `<option value="custom">Custom Dates…</option>`,
  ];
  sel.innerHTML = fixedOptions.join("");
  if ([...sel.options].some((o) => o.value === currentVal)) sel.value = currentVal;
}

async function loadAnalytics() {
  const q = buildQueryParams();
  q.set("top_limit", "20");
  document.getElementById("universeStatus").textContent = "Crunching analytics…";
  const res = await fetch(`/api/analytics?${q.toString()}`);
  if (!res.ok) {
    showToast("Failed to load analytics");
    return;
  }
  state.data = await res.json();
  state.revealed = { artists: false, tracks: false, albums: false, genres: false };
  document.getElementById("universeStatus").textContent = `${fmtNum(state.data.overview.total_plays)} plays · ${state.data.window.label}`;

  // Update CSV/JSON export links
  document.getElementById("btnExportCsv").href = `/api/export/csv?${q.toString()}`;
  document.getElementById("btnExportJson").href = `/api/export/summary?${q.toString()}`;

  renderWrappedSlide();
  renderUniverse();
}

/* =========================================================
   WRAPPED STORY DECK
   ========================================================= */
function renderProgressAndChapters() {
  const prog = document.getElementById("storyProgress");
  prog.innerHTML = SLIDE_TITLES.map((t, idx) =>
    `<div class="progress-seg ${idx < state.slideIndex ? "done" : ""} ${idx === state.slideIndex ? "active" : ""}" data-slide="${idx}" title="${esc(t)}"></div>`
  ).join("");
  prog.querySelectorAll(".progress-seg").forEach((seg) => {
    seg.addEventListener("click", () => {
      state.slideIndex = Number(seg.dataset.slide);
      renderWrappedSlide();
    });
  });

  document.getElementById("storyCounter").textContent = `${state.slideIndex + 1} / ${SLIDE_TITLES.length}`;
  document.getElementById("prevStoryBtn").disabled = state.slideIndex === 0;
  document.getElementById("nextStoryBtn").disabled = state.slideIndex === SLIDE_TITLES.length - 1;

  document.getElementById("chapterList").innerHTML = SLIDE_TITLES.map((t, idx) =>
    `<button class="chapter-item ${idx === state.slideIndex ? "active" : ""}" data-slide="${idx}">${esc(t)}</button>`
  ).join("");
  document.querySelectorAll(".chapter-item").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.slideIndex = Number(btn.dataset.slide);
      document.getElementById("chapterDrawer").classList.add("hidden");
      renderWrappedSlide();
    });
  });
}

function buildInteractiveClockSvg(habits, selectedHour, onSelectCallbackName) {
  const cx = 180, cy = 180, rInner = 54, rOuterMax = 152;
  const maxPlays = Math.max(1, ...Object.values(habits.hours));
  let wedges = "";
  for (let h = 0; h < 24; h++) {
    const key = String(h).padStart(2, "0");
    const plays = habits.hours[key] || 0;
    const ratio = plays / maxPlays;
    const rOuter = rInner + 16 + ratio * (rOuterMax - rInner - 16);
    const a0 = ((h * 15 - 90) * Math.PI) / 180;
    const a1 = (((h + 1) * 15 - 90 - 1.5) * Math.PI) / 180;

    const x1 = cx + rInner * Math.cos(a0), y1 = cy + rInner * Math.sin(a0);
    const x2 = cx + rOuter * Math.cos(a0), y2 = cy + rOuter * Math.sin(a0);
    const x3 = cx + rOuter * Math.cos(a1), y3 = cy + rOuter * Math.sin(a1);
    const x4 = cx + rInner * Math.cos(a1), y4 = cy + rInner * Math.sin(a1);

    const isSelected = selectedHour === key;
    const fill = isSelected
      ? "#1db954"
      : plays === 0
      ? "rgba(255,255,255,0.06)"
      : `rgba(${Math.round(139 - ratio * 110)}, ${Math.round(92 + ratio * 110)}, 246, ${0.35 + ratio * 0.65})`;

    const lx = cx + (rOuterMax + 14) * Math.cos((a0 + a1) / 2);
    const ly = cy + (rOuterMax + 14) * Math.sin((a0 + a1) / 2);
    const label = h % 3 === 0 ? `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" fill="#9ea6c0" font-size="10" text-anchor="middle" dominant-baseline="middle">${key}</text>` : "";

    wedges += `<path class="clock-wedge" data-hour="${key}" data-handler="${onSelectCallbackName}" d="M ${x1.toFixed(1)} ${y1.toFixed(1)} L ${x2.toFixed(1)} ${y2.toFixed(1)} A ${rOuter.toFixed(1)} ${rOuter.toFixed(1)} 0 0 1 ${x3.toFixed(1)} ${y3.toFixed(1)} L ${x4.toFixed(1)} ${y4.toFixed(1)} A ${rInner} ${rInner} 0 0 0 ${x1.toFixed(1)} ${y1.toFixed(1)} Z" fill="${fill}" stroke="rgba(255,255,255,0.12)" stroke-width="1"><title>${key}:00 — ${plays} plays</title></path>${label}`;
  }

  return `<svg viewBox="0 0 360 360" class="clock-svg">${wedges}<circle cx="${cx}" cy="${cy}" r="48" fill="rgba(10,12,20,0.9)" stroke="rgba(255,255,255,0.12)"/><text x="${cx}" y="${cy - 6}" fill="#1db954" font-size="12" font-weight="700" text-anchor="middle">PEAK</text><text x="${cx}" y="${cy + 14}" fill="#ffffff" font-size="16" font-weight="800" text-anchor="middle">${esc(habits.most_active_hour || "--")}:00</text></svg>`;
}

function renderTop20Section(items, kind, revealed) {
  if (!items || !items.length) return `<p class="muted">No records in this period.</p>`;
  const visible = revealed ? items : items.slice(0, 5);
  const rows = visible.map((it, i) => {
    const idx = i + 1;
    if (kind === "artists") {
      const img = it.image_url || fallbackAvatar(it.artist, "#1db954");
      return `
        <div class="rank-row" data-entity-kind="artist" data-entity-q="${esc(it.artist)}" style="cursor:pointer;">
          <div class="rank-num">#${idx}</div>
          <img class="rank-img round" src="${esc(img)}" alt="" />
          <div class="rank-info">
            <strong>${esc(it.artist)}</strong>
            <span>${esc(it.loyalty_label)} · Loyalty ${it.loyalty_score}/100 · ${it.distinct_days} days</span>
          </div>
          <div class="rank-right">
            <div><strong>${fmtNum(it.plays)}</strong><span class="muted" style="display:block;font-size:0.75rem;">${it.share_pct}%</span></div>
          </div>
        </div>`;
    }
    if (kind === "tracks") {
      const img = it.album_image_url || it.artist_image_url || fallbackAvatar(it.track, "#ff5a1f");
      return `
        <div class="rank-row">
          <div class="rank-num">#${idx}</div>
          <img class="rank-img" src="${esc(img)}" alt="" />
          <div class="rank-info" data-entity-kind="track" data-entity-q="${esc(it.track_key)}" style="cursor:pointer;">
            <strong>${esc(it.track)}</strong>
            <span>${esc(it.artist)} · ${it.distinct_days} days</span>
          </div>
          <div class="rank-right">
            <button class="btn-mini play-track-btn" data-track-idx="${i}">▶</button>
            <div><strong>${fmtNum(it.plays)}</strong><span class="muted" style="display:block;font-size:0.75rem;">plays</span></div>
          </div>
        </div>`;
    }
    if (kind === "albums") {
      const img = it.image_url || fallbackAvatar(it.album, "#8b5cf6");
      const expText = it.exploration_pct !== null ? `${it.distinct_tracks_played}/${it.total_tracks} tracks (${it.exploration_pct}%)` : `${it.distinct_tracks_played} tracks played · total unavailable`;
      const timeText = it.measured_ms > 0 ? `${fmtHours(it.measured_ms)} measured` : `~${fmtHours(it.estimated_ms)} est.`;
      return `
        <div class="rank-row" data-entity-kind="album" data-entity-q="${esc(it.album_key)}" style="cursor:pointer;">
          <div class="rank-num">#${idx}</div>
          <img class="rank-img" src="${esc(img)}" alt="" />
          <div class="rank-info">
            <strong>${esc(it.album)}</strong>
            <span>${esc(it.artist)} · ${esc(expText)}</span>
          </div>
          <div class="rank-right">
            <div><strong>${fmtNum(it.plays)} plays</strong><span class="muted" style="display:block;font-size:0.75rem;">${esc(timeText)}</span></div>
          </div>
        </div>`;
    }
    // genres
    return `
      <div class="bar-row">
        <div class="bar-row-head">
          <span><strong>#${idx} ${esc(it.genre)}</strong></span>
          <span>${fmtNum(it.plays)} tag hits (${it.share_pct}%)</span>
        </div>
        <div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, it.share_pct * 3.5)}%"></div></div>
      </div>`;
  }).join("");

  const remainingCount = Math.max(0, items.length - 5);
  const btn = remainingCount > 0
    ? `<div class="reveal-btn-wrap"><button class="btn-accent toggle-top20-btn" data-kind="${kind}">${revealed ? "Show Top 5 Only ↑" : `Reveal Remaining Top ${items.length} (#6–${items.length}) ↓`}</button></div>`
    : "";

  return `<div class="rank-list">${rows}</div>${btn}`;
}

function renderWrappedSlide() {
  renderProgressAndChapters();
  const stage = document.getElementById("storyStage");
  const d = state.data;
  if (!d) return;

  const ov = d.overview;
  const winLabel = d.window.label;
  let html = "";

  if (state.slideIndex === 0) {
    const hoursValue = ov.measured_listening_hours !== null
      ? `${fmtNum(ov.measured_listening_hours)} hrs`
      : `~${fmtNum(ov.estimated_track_duration_hours)} hrs`;
    const hoursLabel = ov.measured_listening_hours !== null
      ? "Measured Listening Time"
      : "Estimated Track Duration";
    const yearPhrase = d.window.year ? `In ${d.window.year}` : `From ${winLabel}`;
    html = `
      <div class="story-slide">
        <span class="eyebrow">01 · THE OPENING — YOUR MUSICAL YEAR (${esc(winLabel)})</span>
        <h1 class="hero-title">${esc(yearPhrase)}, you didn't just listen to music.<br/><span class="hero-serif">You built a soundtrack to your life.</span></h1>
        <p class="lead-copy">${esc(ov.duration_note)}</p>
        <div class="stat-tiles">
          <div class="stat-tile"><span>${esc(hoursLabel)}</span><strong>${esc(hoursValue)}</strong><small>${ov.measured_coverage_pct}% measured from exports</small></div>
          <div class="stat-tile"><span>Recorded Plays</span><strong>${fmtNum(ov.total_plays)}</strong><small>${ov.active_days} active days (${ov.avg_plays_per_active_day}/day)</small></div>
          <div class="stat-tile"><span>Unique Artists</span><strong>${fmtNum(ov.unique_artists)}</strong><small>Across ${fmtNum(ov.unique_albums)} albums</small></div>
          <div class="stat-tile"><span>Unique Tracks</span><strong>${fmtNum(ov.unique_tracks)}</strong><small>Repeat ratio ${d.behaviour.repeat_listening_ratio}x</small></div>
        </div>
        <div class="reveal-btn-wrap">
          <button class="btn-accent" id="beginWrappedBtn">Begin Your Wrapped →</button>
          <button class="btn-ghost" id="slideUploadDbBtn">⬆ Upload spotify_wrapped.db</button>
        </div>
      </div>`;
  } else if (state.slideIndex === 1) {
    const f26 = ov.first_play_2026 || ov.first_play;
    const fWin = ov.first_play;
    const art = (f26 && (f26.album_image_url || f26.artist_image_url)) || fallbackAvatar(f26 ? f26.track : "2026", "#22d3ee");
    html = `
      <div class="story-slide">
        <span class="eyebrow">02 · FIRST SONG PLAYED IN 2026</span>
        ${f26 ? `
          <div class="spotlight-grid">
            <div class="spotlight-art-wrap"><img class="spotlight-art" src="${esc(art)}" alt="" /></div>
            <div>
              <h2 class="hero-title">${esc(f26.track)}</h2>
              <p class="lead-copy"><strong>${esc(f26.artist)}</strong> — <em>${esc(f26.album)}</em><br/>First pressed play in 2026 on <strong>${esc(f26.played_at_local)}</strong></p>
              <div class="reveal-btn-wrap">
                <button class="btn-accent" id="playFirst2026Btn">▶ Play Track</button>
                ${fWin && fWin.played_at_utc !== f26.played_at_utc ? `<span class="muted">Window opener (${esc(winLabel)}): <strong>${esc(fWin.track)}</strong> by ${esc(fWin.artist)} (${esc(fWin.played_at_local)})</span>` : ""}
              </div>
            </div>
          </div>
        ` : `<p class="lead-copy">No plays recorded for 2026 yet.</p>`}
      </div>`;
  } else if (state.slideIndex === 2) {
    const p = d.personality.primary;
    const sec = d.personality.secondary;
    html = `
      <div class="story-slide">
        <span class="eyebrow">03 · YOUR LISTENING PERSONALITY</span>
        <div class="two-col">
          <div>
            <span class="personality-badge">Primary Archetype · ${esc(p.confidence)} confidence</span>
            <h2 class="hero-title" style="font-size:clamp(1.8rem,3.4vw,3rem);">${esc(p.title)}</h2>
            <p class="lead-copy">${esc(p.description)}</p>
            <ul style="padding-left:18px; color:#d6dcf0; line-height:1.8;">
              ${(p.evidence || []).map((e) => `<li>${esc(e)}</li>`).join("")}
            </ul>
            ${sec ? `<div class="stat-tile" style="margin-top:16px;"><span>Secondary Personality</span><strong>${esc(sec.title)}</strong><small>${esc((sec.evidence || [])[0] || sec.description)}</small></div>` : ""}
          </div>
          <div>
            <h3 style="margin-bottom:14px;">Measured Personality Breakdown</h3>
            ${(d.personality.all_scores || []).map((item) => `
              <div class="bar-row">
                <div class="bar-row-head"><strong>${esc(item.title)}</strong><span>${item.score}/100</span></div>
                <div class="bar-track"><div class="bar-fill" style="width:${item.score}%"></div></div>
              </div>
            `).join("")}
          </div>
        </div>
      </div>`;
  } else if (state.slideIndex === 3) {
    const topA = d.artists.top[0];
    const ins = d.artists.insights;
    html = `
      <div class="story-slide">
        <span class="eyebrow">04 · YOUR #1 ARTIST</span>
        ${topA ? `
          <div class="spotlight-grid">
            <img class="spotlight-art" style="border-radius:50%;" src="${esc(topA.image_url || fallbackAvatar(topA.artist, "#1db954"))}" alt="" />
            <div>
              <h2 class="hero-title">${esc(topA.artist)}</h2>
              <p class="lead-copy">You played <strong>${esc(topA.artist)}</strong> <strong>${fmtNum(topA.plays)}</strong> times across <strong>${topA.distinct_days}</strong> different days (${topA.share_pct}% of your plays).</p>
              <div class="stat-tiles">
                <div class="stat-tile"><span>Loyalty Score</span><strong>${topA.loyalty_score}/100</strong><small>${esc(topA.loyalty_label)}</small></div>
                <div class="stat-tile"><span>Tracks Explored</span><strong>${topA.unique_tracks_played}</strong><small>Across ${topA.unique_albums_played} albums</small></div>
                <div class="stat-tile"><span>Most Consistent</span><strong>${esc(ins.most_consistent ? ins.most_consistent.artist : "—")}</strong><small>${ins.most_consistent ? `${ins.most_consistent.months_present} months active` : ""}</small></div>
              </div>
            </div>
          </div>
        ` : `<p class="muted">No artist plays in this period.</p>`}
      </div>`;
  } else if (state.slideIndex === 4) {
    html = `
      <div class="story-slide">
        <span class="eyebrow">05 · MOST STREAMED ARTISTS (TOP 20)</span>
        <h2 class="hero-title" style="font-size:clamp(1.7rem,3vw,2.6rem);">Your Top 5 first — tap below to unlock #6 to #20.</h2>
        ${renderTop20Section(d.artists.top, "artists", state.revealed.artists)}
      </div>`;
  } else if (state.slideIndex === 5) {
    const topT = d.tracks.top[0];
    const ins = d.tracks.insights;
    html = `
      <div class="story-slide">
        <span class="eyebrow">06 · MOST STREAMED TRACKS & OBSESSIONS (TOP 20)</span>
        ${topT ? `
          <div class="stat-tiles" style="margin-top:4px;">
            <div class="stat-tile"><span>#1 Track (${fmtNum(topT.plays)} plays)</span><strong style="font-size:1.25rem;">${esc(topT.track)}</strong><small>${esc(topT.artist)} · <button class="btn-mini" id="playTopTrackBtn">▶ Play</button></small></div>
            <div class="stat-tile"><span>Single-Day Repeat Record</span><strong style="font-size:1.25rem;">${ins.highest_single_day ? `${ins.highest_single_day.max_single_day_plays}x in 1 day` : "—"}</strong><small>${ins.highest_single_day ? `${esc(ins.highest_single_day.track)} (${esc(ins.highest_single_day.max_single_day_date)})` : ""}</small></div>
            <div class="stat-tile"><span>Longest-Running Favourite</span><strong style="font-size:1.25rem;">${esc(ins.longest_running ? ins.longest_running.track : "—")}</strong><small>${ins.longest_running ? `${ins.longest_running.months_present} months · ${ins.longest_running.span_days}d span` : ""}</small></div>
          </div>
        ` : ""}
        ${renderTop20Section(d.tracks.top, "tracks", state.revealed.tracks)}
      </div>`;
  } else if (state.slideIndex === 6) {
    const list = state.albumSort === "time" ? d.albums.top_by_time : d.albums.top;
    const byP = d.albums.insights.most_played_by_plays;
    const byT = d.albums.insights.most_played_by_time;
    html = `
      <div class="story-slide">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;">
          <span class="eyebrow">07 · MOST STREAMED ALBUMS (TOP 20)</span>
          <div class="seg-toggle">
            <button class="seg-btn ${state.albumSort === "plays" ? "active" : ""}" data-wrap-album-sort="plays">Sort by Plays</button>
            <button class="seg-btn ${state.albumSort === "time" ? "active" : ""}" data-wrap-album-sort="time">Sort by Time</button>
          </div>
        </div>
        <p class="lead-copy" style="margin-bottom:10px;">
          Most plays: <strong>${esc(byP ? byP.album : "—")}</strong> · Most time: <strong>${esc(byT ? byT.album : "—")}</strong>
        </p>
        ${renderTop20Section(list, "albums", state.revealed.albums)}
      </div>`;
  } else if (state.slideIndex === 7) {
    const g = d.genres;
    html = `
      <div class="story-slide">
        <span class="eyebrow">08 · MOST STREAMED GENRES (TOP 20)</span>
        <h2 class="hero-title" style="font-size:clamp(1.7rem,3vw,2.6rem);">Your Sonic Fingerprint</h2>
        <div class="stat-tiles">
          <div class="stat-tile"><span>Shannon Diversity (H)</span><strong>${g.shannon_diversity_index}</strong><small>Evenness: ${g.normalized_evenness}</small></div>
          <div class="stat-tile"><span>Unique Genres</span><strong>${g.unique_genres}</strong><small>Metadata coverage: ${g.metadata_coverage_pct}% of plays</small></div>
          <div class="stat-tile"><span>Top Genre Loyalty</span><strong>${g.top_genre_loyalty_pct}%</strong><small>${g.top[0] ? esc(g.top[0].genre) : "—"}</small></div>
        </div>
        ${renderTop20Section(g.top, "genres", state.revealed.genres)}
      </div>`;
  } else if (state.slideIndex === 8) {
    const h = d.habits;
    const selHour = state.selectedClockHour || h.most_active_hour || "00";
    const hd = h.hour_details[selHour] || { plays: 0, top_artists: [], top_tracks: [] };
    html = `
      <div class="story-slide">
        <span class="eyebrow">09 · YOUR 24-HOUR LISTENING CLOCK</span>
        <div class="clock-layout">
          <div>${buildInteractiveClockSvg(h, selHour, "wrappedClockClick")}</div>
          <div>
            <h2 class="hero-title" style="font-size:2rem;">Hour ${esc(selHour)}:00 — ${fmtNum(hd.plays)} plays</h2>
            <p class="muted" style="margin-bottom:14px;">Click any wedge on the clock to inspect what you listened to during that hour.</p>
            <div class="stat-tiles">
              <div class="stat-tile"><span>Top Artists at ${esc(selHour)}:00</span><small>${hd.top_artists.map((a) => `${esc(a.artist)} (${a.plays})`).join("<br/>") || "No plays"}</small></div>
              <div class="stat-tile"><span>Top Tracks at ${esc(selHour)}:00</span><small>${hd.top_tracks.map((t) => `${esc(t.track)} (${t.plays})`).join("<br/>") || "No plays"}</small></div>
            </div>
            <div class="stat-tiles">
              <div class="stat-tile"><span>Longest Streak</span><strong>${h.longest_streak.days} days</strong><small>${esc(h.longest_streak.start || "")} → ${esc(h.longest_streak.end || "")}</small></div>
              <div class="stat-tile"><span>Busiest Day</span><strong>${h.most_active_day ? fmtNum(h.most_active_day.plays) : 0} plays</strong><small>${esc(h.most_active_day ? h.most_active_day.date : "—")}</small></div>
              <div class="stat-tile"><span>Peak Weekday</span><strong>${esc(h.most_active_weekday || "—")}</strong><small>Night share: ${h.time_of_day_pct.Night}%</small></div>
            </div>
          </div>
        </div>
      </div>`;
  } else if (state.slideIndex === 9) {
    const ev = d.evolution;
    html = `
      <div class="story-slide">
        <span class="eyebrow">10 · YOUR MUSICAL EVOLUTION</span>
        <h2 class="hero-title" style="font-size:clamp(1.7rem,3vw,2.6rem);">How your taste shifted over time</h2>
        ${ev.narratives.map((n) => `<p class="lead-copy" style="margin-bottom:10px;">“${esc(n)}”</p>`).join("")}
        <div class="stat-tiles">
          <div class="stat-tile"><span>Most Diverse Month</span><strong>${esc(ev.most_diverse_month ? ev.most_diverse_month.month : "—")}</strong><small>Shannon H: ${ev.most_diverse_month ? ev.most_diverse_month.genre_diversity : 0}</small></div>
          <div class="stat-tile"><span>Most Repetitive Month</span><strong>${esc(ev.most_repetitive_month ? ev.most_repetitive_month.month : "—")}</strong><small>${ev.most_repetitive_month ? ev.most_repetitive_month.repeat_ratio : 0}x repeat ratio</small></div>
          <div class="stat-tile"><span>Biggest Discovery Month</span><strong>${esc(ev.discovery_month ? ev.discovery_month.month : "—")}</strong><small>${ev.discovery_month ? ev.discovery_month.new_artists_count : 0} new artists</small></div>
        </div>
        <div class="timeline-scroll" style="margin-top:16px;">
          ${ev.months.slice(-6).map((m) => `
            <div class="month-card">
              <h4>${esc(m.month)}</h4>
              <p><strong>${fmtNum(m.plays)}</strong> plays · ${m.unique_artists} artists</p>
              <p>Top Artist: <strong>${esc(m.top_artist.artist)}</strong></p>
              <p>Top Track: ${esc(m.top_track.track)}</p>
              <p>Genre: ${esc(m.dominant_genre)}</p>
            </div>
          `).join("")}
        </div>
      </div>`;
  } else if (state.slideIndex === 10) {
    const disc = d.discoveries;
    html = `
      <div class="story-slide">
        <span class="eyebrow">11 · THE UNEXPECTED DISCOVERIES</span>
        <h2 class="hero-title" style="font-size:clamp(1.7rem,3vw,2.6rem);">Beyond the surface numbers</h2>
        <div class="stat-tiles">
          <div class="stat-tile"><span>Comeback Artist</span><strong style="font-size:1.2rem;">${esc(disc.comeback_artist ? disc.comeback_artist.artist : "—")}</strong><small>${disc.comeback_artist ? `Returned after ${disc.comeback_artist.gap_days}d break` : "None >= 30d"}</small></div>
          <div class="stat-tile"><span>Hidden Obsession</span><strong style="font-size:1.2rem;">${esc(disc.hidden_obsession ? disc.hidden_obsession.artist : "—")}</strong><small>${disc.hidden_obsession ? `${disc.hidden_obsession.plays} plays on ${disc.hidden_obsession.unique_tracks_played} track(s)` : ""}</small></div>
          <div class="stat-tile"><span>Forgotten Favourite</span><strong style="font-size:1.2rem;">${esc(disc.forgotten_favourite ? disc.forgotten_favourite.track : "—")}</strong><small>${disc.forgotten_favourite ? `${disc.forgotten_favourite.plays} early plays, then quiet` : "None detected"}</small></div>
          <div class="stat-tile"><span>Deep-Cut Album Champion</span><strong style="font-size:1.2rem;">${esc(disc.deep_cut_champion ? disc.deep_cut_champion.album : "Unavailable")}</strong><small>${disc.deep_cut_champion ? `${disc.deep_cut_champion.exploration_pct}% explored (${disc.deep_cut_champion.distinct_tracks_played}/${disc.deep_cut_champion.total_tracks})` : "Enrich album metadata to compute"}</small></div>
          <div class="stat-tile"><span>One-Hit Wonders</span><strong>${fmtNum(disc.one_hit_wonders_count)}</strong><small>Artists played exactly once</small></div>
          <div class="stat-tile"><span>Long-Distance Relationship</span><strong style="font-size:1.2rem;">${esc(disc.long_distance_relationship ? disc.long_distance_relationship.artist : "—")}</strong><small>${disc.long_distance_relationship ? `Present in ${disc.long_distance_relationship.months_present} months` : ""}</small></div>
        </div>
      </div>`;
  } else {
    const top5A = d.artists.top.slice(0, 5).map((a, i) => `#${i + 1} ${a.artist} (${a.plays})`).join(" · ");
    const top5T = d.tracks.top.slice(0, 5).map((t, i) => `#${i + 1} ${t.track} (${t.plays})`).join(" · ");
    html = `
      <div class="story-slide">
        <span class="eyebrow">12 · YOUR FINAL MUSICAL SUMMARY</span>
        <h2 class="hero-title">${esc(d.personality.primary.title)}</h2>
        <p class="lead-copy"><strong>${fmtNum(ov.total_plays)}</strong> plays · <strong>${fmtNum(ov.unique_artists)}</strong> artists · <strong>${fmtNum(ov.unique_tracks)}</strong> tracks · <strong>${esc(d.genres.top[0] ? d.genres.top[0].genre : "Mixed")}</strong></p>
        <div class="stat-tiles">
          <div class="stat-tile"><span>Top 5 Artists</span><small style="color:#fff;font-size:0.86rem;">${esc(top5A)}</small></div>
          <div class="stat-tile"><span>Top 5 Tracks</span><small style="color:#fff;font-size:0.86rem;">${esc(top5T)}</small></div>
        </div>
        <div class="reveal-btn-wrap">
          <button class="btn-accent" id="openShareCardBtn">🖼 Generate Shareable PNG Card</button>
          <a class="btn-ghost" href="/api/export/summary?${buildQueryParams().toString()}">⬇ Export JSON Report</a>
          <button class="btn-ghost" id="jumpUniverseBtn">🪐 Explore Full Music Universe →</button>
        </div>
      </div>`;
  }

  stage.innerHTML = html;
  bindSlideHandlers();
}

function bindSlideHandlers() {
  const beginBtn = document.getElementById("beginWrappedBtn");
  if (beginBtn) {
    beginBtn.onclick = () => {
      const playable = (state.data?.tracks?.top || []).find((t) => t.preview_url || t.spotify_id);
      if (playable && !state.currentAudioTrack) playTrack(playable);
      state.slideIndex = 1;
      renderWrappedSlide();
    };
  }
  const uploadBtn = document.getElementById("slideUploadDbBtn");
  if (uploadBtn) uploadBtn.onclick = () => document.getElementById("quickDbInput").click();

  const play2026 = document.getElementById("playFirst2026Btn");
  if (play2026) {
    play2026.onclick = () => playTrack(state.data.overview.first_play_2026 || state.data.overview.first_play);
  }
  const playTop = document.getElementById("playTopTrackBtn");
  if (playTop) playTop.onclick = () => playTrack(state.data.tracks.top[0]);

  document.querySelectorAll(".play-track-btn").forEach((btn) => {
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.trackIdx);
      playTrack(state.data.tracks.top[idx]);
    });
  });

  document.querySelectorAll(".toggle-top20-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      const k = btn.dataset.kind;
      state.revealed[k] = !state.revealed[k];
      renderWrappedSlide();
    });
  });

  document.querySelectorAll("[data-wrap-album-sort]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.albumSort = btn.dataset.wrapAlbumSort;
      renderWrappedSlide();
    });
  });

  document.querySelectorAll("[data-handler='wrappedClockClick']").forEach((wedge) => {
    wedge.addEventListener("click", () => {
      state.selectedClockHour = wedge.dataset.hour;
      renderWrappedSlide();
    });
  });

  document.querySelectorAll("[data-entity-kind]").forEach((el) => {
    el.addEventListener("click", () => openEntityModal(el.dataset.entityKind, el.dataset.entityQ));
  });

  const shareBtn = document.getElementById("openShareCardBtn");
  if (shareBtn) shareBtn.onclick = generateShareCard;

  const jumpBtn = document.getElementById("jumpUniverseBtn");
  if (jumpBtn) jumpBtn.onclick = () => switchMode("universe");
}

/* =========================================================
   SHAREABLE PNG CARD GENERATOR
   ========================================================= */
function generateShareCard() {
  const d = state.data;
  if (!d) return;
  const canvas = document.getElementById("shareCanvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width, H = canvas.height;

  const grad = ctx.createLinearGradient(0, 0, W, H);
  grad.addColorStop(0, "#0b132b");
  grad.addColorStop(0.5, "#1b113a");
  grad.addColorStop(1, "#071a12");
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, W, H);

  // Decorative glow circles
  const g1 = ctx.createRadialGradient(220, 260, 20, 220, 260, 420);
  g1.addColorStop(0, "rgba(29, 185, 84, 0.35)");
  g1.addColorStop(1, "transparent");
  ctx.fillStyle = g1;
  ctx.fillRect(0, 0, W, H);

  ctx.fillStyle = "#1db954";
  ctx.font = "bold 32px Inter, sans-serif";
  ctx.fillText("MY WRAPPED · " + d.window.label.toUpperCase(), 72, 100);

  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 68px Syne, sans-serif";
  ctx.fillText(d.personality.primary.title, 72, 190);

  ctx.fillStyle = "#cbd5e1";
  ctx.font = "30px Inter, sans-serif";
  const hrs = d.overview.measured_listening_hours !== null
    ? `${fmtNum(d.overview.measured_listening_hours)} measured hrs`
    : `~${fmtNum(d.overview.estimated_track_duration_hours)} est. hrs`;
  ctx.fillText(`${fmtNum(d.overview.total_plays)} plays · ${fmtNum(d.overview.unique_artists)} artists · ${hrs}`, 72, 250);

  ctx.fillStyle = "#1db954";
  ctx.font = "bold 28px Inter, sans-serif";
  ctx.fillText("TOP 5 ARTISTS", 72, 350);
  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 36px Inter, sans-serif";
  d.artists.top.slice(0, 5).forEach((a, i) => {
    ctx.fillText(`${i + 1}. ${a.artist} (${a.plays})`, 72, 405 + i * 54);
  });

  ctx.fillStyle = "#ec4899";
  ctx.font = "bold 28px Inter, sans-serif";
  ctx.fillText("TOP 5 TRACKS", 72, 720);
  ctx.fillStyle = "#ffffff";
  ctx.font = "bold 34px Inter, sans-serif";
  d.tracks.top.slice(0, 5).forEach((t, i) => {
    ctx.fillText(`${i + 1}. ${t.track} — ${t.artist}`, 72, 775 + i * 54);
  });

  ctx.fillStyle = "#94a3b8";
  ctx.font = "28px Inter, sans-serif";
  ctx.fillText(`Top Genre: ${d.genres.top[0] ? d.genres.top[0].genre : "—"} · Peak Hour: ${d.habits.most_active_hour_label}`, 72, 1140);
  ctx.fillText("Generated locally from personal Spotify archive", 72, 1250);

  document.getElementById("downloadShareLink").href = canvas.toDataURL("image/png");
  document.getElementById("shareModal").classList.remove("hidden");
}

/* =========================================================
   UNIVERSE DASHBOARD RENDERING
   ========================================================= */
function destroyChart(id) {
  if (state.charts[id]) {
    state.charts[id].destroy();
    delete state.charts[id];
  }
}

function renderUniverse() {
  const d = state.data;
  if (!d) return;
  const ov = d.overview;
  document.getElementById("uWindowSubtitle").textContent = `Window: ${d.window.label} · Timezone UTC${state.tzOffset >= 0 ? "+" : ""}${(state.tzOffset / 60).toFixed(0)}`;
  document.getElementById("uDurationNotice").textContent = ov.duration_note;

  // 1. Overview
  document.getElementById("uOverviewGrid").innerHTML = `
    <div class="card span-2">
      <div class="stat-tiles">
        <div class="stat-tile"><span>Recorded Plays</span><strong>${fmtNum(ov.total_plays)}</strong><small>${ov.active_days} active days</small></div>
        <div class="stat-tile"><span>${ov.measured_listening_hours !== null ? "Measured Listening" : "Est. Track Duration"}</span><strong>${ov.measured_listening_hours !== null ? `${fmtNum(ov.measured_listening_hours)}h` : `~${fmtNum(ov.estimated_track_duration_hours)}h`}</strong><small>${ov.measured_coverage_pct}% measured</small></div>
        <div class="stat-tile"><span>Unique Artists</span><strong>${fmtNum(ov.unique_artists)}</strong><small>${d.discovery.new_to_library_artists_count} new to window</small></div>
        <div class="stat-tile"><span>Unique Tracks</span><strong>${fmtNum(ov.unique_tracks)}</strong><small>${fmtNum(ov.unique_albums)} albums</small></div>
      </div>
    </div>
    <div class="card"><h3>Top 5 Artists</h3>${renderTop20Section(d.artists.top.slice(0, 5), "artists", true)}</div>
    <div class="card"><h3>Top 5 Tracks</h3>${renderTop20Section(d.tracks.top.slice(0, 5), "tracks", true)}</div>
  `;

  // 2. Artists
  document.getElementById("uArtistsContent").innerHTML = `
    <div class="card span-2"><h3>Top 20 Artists (Click any artist for history)</h3>${renderTop20Section(d.artists.top, "artists", true)}</div>
  `;

  // 3. Tracks
  document.getElementById("uTracksContent").innerHTML = `
    <div class="card span-2"><h3>Top 20 Tracks</h3>${renderTop20Section(d.tracks.top, "tracks", true)}</div>
  `;

  // 4. Albums
  const albList = state.albumSort === "time" ? d.albums.top_by_time : d.albums.top;
  document.getElementById("uAlbumsContent").innerHTML = `
    <div class="card span-2"><h3>Top 20 Albums (${state.albumSort === "time" ? "By Time" : "By Plays"})</h3>${renderTop20Section(albList, "albums", true)}</div>
  `;

  // 5. Genres
  document.getElementById("uGenresContent").innerHTML = `
    <div class="card">
      <h3>Genre Distribution</h3>
      <canvas id="uGenreChart"></canvas>
      <p class="muted" style="margin-top:12px;">Shannon Diversity Index: <strong>${d.genres.shannon_diversity_index}</strong> · Evenness: <strong>${d.genres.normalized_evenness}</strong> · Metadata coverage: <strong>${d.genres.metadata_coverage_pct}%</strong></p>
    </div>
    <div class="card">
      <h3>Top 20 Genres</h3>
      ${renderTop20Section(d.genres.top, "genres", true)}
    </div>
  `;
  destroyChart("uGenreChart");
  if (d.genres.top.length) {
    state.charts.uGenreChart = new Chart(document.getElementById("uGenreChart"), {
      type: "doughnut",
      data: {
        labels: d.genres.top.slice(0, 8).map((g) => g.genre),
        datasets: [{ data: d.genres.top.slice(0, 8).map((g) => g.plays), backgroundColor: ["#1db954", "#8b5cf6", "#ec4899", "#ff5a1f", "#22d3ee", "#f59e0b", "#6366f1", "#14b8a6"] }],
      },
      options: { plugins: { legend: { labels: { color: "#e2e8f0" } } } },
    });
  }

  // 6. Habits
  const selHour = state.selectedClockHour || d.habits.most_active_hour || "00";
  const hd = d.habits.hour_details[selHour] || { plays: 0, top_artists: [], top_tracks: [] };
  document.getElementById("uHabitsContent").innerHTML = `
    <div class="card">
      <h3>24-Hour Listening Clock (Click any hour)</h3>
      ${buildInteractiveClockSvg(d.habits, selHour, "universeClockClick")}
      <p class="muted" style="margin-top:10px;"><strong>Hour ${esc(selHour)}:00</strong> (${hd.plays} plays): Top — ${hd.top_artists.map((a) => `${esc(a.artist)} (${a.plays})`).join(", ") || "None"}</p>
    </div>
    <div class="card">
      <h3>Hourly Distribution</h3>
      <canvas id="uHourChart"></canvas>
      <h3 style="margin-top:18px;">Weekday Pattern</h3>
      <canvas id="uWeekdayChart"></canvas>
    </div>
  `;
  destroyChart("uHourChart");
  state.charts.uHourChart = new Chart(document.getElementById("uHourChart"), {
    type: "bar",
    data: {
      labels: Object.keys(d.habits.hours),
      datasets: [{ label: "Plays", data: Object.values(d.habits.hours), backgroundColor: "#8b5cf6" }],
    },
    options: { scales: { x: { ticks: { color: "#9ea6c0" } }, y: { ticks: { color: "#9ea6c0" } } } },
  });
  destroyChart("uWeekdayChart");
  state.charts.uWeekdayChart = new Chart(document.getElementById("uWeekdayChart"), {
    type: "line",
    data: {
      labels: Object.keys(d.habits.weekdays),
      datasets: [{ label: "Plays", data: Object.values(d.habits.weekdays), borderColor: "#1db954", backgroundColor: "rgba(29,185,84,0.18)", fill: true }],
    },
    options: { scales: { x: { ticks: { color: "#9ea6c0" } }, y: { ticks: { color: "#9ea6c0" } } } },
  });

  // 7. Evolution
  document.getElementById("uEvolutionContent").innerHTML = `
    <div class="card span-2">
      <h3>Monthly Activity Trend</h3>
      <canvas id="uEvolutionChart" height="90"></canvas>
      <div style="margin-top:12px;">${d.evolution.narratives.map((n) => `<p class="muted">• ${esc(n)}</p>`).join("")}</div>
    </div>
    <div class="card span-2">
      <h3>Month-by-Month Timeline</h3>
      <div class="timeline-scroll">
        ${d.evolution.months.map((m) => `
          <div class="month-card">
            <h4>${esc(m.month)}</h4>
            <p><strong>${fmtNum(m.plays)}</strong> plays · ${m.active_days} days</p>
            <p>Top Artist: <strong>${esc(m.top_artist.artist)}</strong> (${m.top_artist.plays})</p>
            <p>Top Album: ${esc(m.top_album.album)}</p>
            <p>Genre: ${esc(m.dominant_genre)} · H=${m.genre_diversity}</p>
          </div>
        `).join("")}
      </div>
    </div>
  `;
  destroyChart("uEvolutionChart");
  state.charts.uEvolutionChart = new Chart(document.getElementById("uEvolutionChart"), {
    type: "line",
    data: {
      labels: d.evolution.months.map((m) => m.month),
      datasets: [{ label: "Monthly Plays", data: d.evolution.months.map((m) => m.plays), borderColor: "#22d3ee", backgroundColor: "rgba(34,211,238,0.16)", fill: true }],
    },
    options: { scales: { x: { ticks: { color: "#9ea6c0" } }, y: { ticks: { color: "#9ea6c0" } } } },
  });

  // 8. Discoveries
  const disc = d.discoveries;
  document.getElementById("uDiscoveriesContent").innerHTML = `
    <div class="card">
      <h3>Returning & Comeback Artists</h3>
      ${(d.discovery.returning_artists_sample || []).map((a) => `<div class="rank-row"><div>↺</div><img class="rank-img round" src="${esc(a.image_url || fallbackAvatar(a.artist))}" alt=""/><div class="rank-info"><strong>${esc(a.artist)}</strong><span>Gap of ${a.gap_days} days</span></div><div>${a.plays} plays</div></div>`).join("") || `<p class="muted">No returning artists with 30+ day gaps.</p>`}
    </div>
    <div class="card">
      <h3>One-Hit Wonders & Highlights</h3>
      <p class="muted" style="margin-bottom:10px;">Artists played once in window: <strong>${fmtNum(disc.one_hit_wonders_count)}</strong></p>
      <p class="muted">Forgotten Favourite: <strong>${esc(disc.forgotten_favourite ? `${disc.forgotten_favourite.track} — ${disc.forgotten_favourite.artist}` : "None")}</strong></p>
      <p class="muted">Hidden Obsession: <strong>${esc(disc.hidden_obsession ? disc.hidden_obsession.artist : "—")}</strong></p>
    </div>
  `;

  // Bind Universe dynamic click events
  document.querySelectorAll(".universe-experience .play-track-btn").forEach((btn) => {
    btn.onclick = (e) => {
      e.stopPropagation();
      playTrack(d.tracks.top[Number(btn.dataset.trackIdx)]);
    };
  });
  document.querySelectorAll(".universe-experience [data-entity-kind]").forEach((el) => {
    el.onclick = () => openEntityModal(el.dataset.entityKind, el.dataset.entityQ);
  });
  document.querySelectorAll("[data-handler='universeClockClick']").forEach((w) => {
    w.onclick = () => {
      state.selectedClockHour = w.dataset.hour;
      renderUniverse();
    };
  });

  renderDataLogs();
}

function renderDataLogs() {
  if (!state.meta) return;
  const c = state.meta.metadata_coverage;
  document.getElementById("uDataLogs").innerHTML = `
    <div class="stat-tiles">
      <div class="stat-tile"><span>Artists with Photos</span><strong>${c.artists_with_images}/${c.total_artists}</strong></div>
      <div class="stat-tile"><span>Albums with Covers</span><strong>${c.albums_with_images}/${c.total_albums}</strong></div>
      <div class="stat-tile"><span>Tracks with Previews</span><strong>${c.tracks_with_previews}</strong></div>
    </div>
    <h4 style="margin:12px 0 8px;">Recent Sync Logs</h4>
    ${(state.meta.sync_logs || []).map((s) => `<p class="muted">${esc(s.ran_at_utc)} · <strong>${esc(s.status)}</strong> · +${s.tracks_added} tracks · ${esc(s.message || "")}</p>`).join("") || `<p class="muted">No sync logs yet.</p>`}
  `;
}

/* =========================================================
   LISTENING DIARY
   ========================================================= */
async function loadDiaryMonth(monthStr = "") {
  const q = new URLSearchParams({ tz_offset: String(state.tzOffset) });
  if (monthStr) q.set("month", monthStr);
  const res = await fetch(`/api/diary?${q.toString()}`);
  if (!res.ok) return;
  const cal = await res.json();
  state.diaryMonth = cal.month;
  document.getElementById("diaryMonthInput").value = cal.month;

  const [y, m] = cal.month.split("-").map(Number);
  const firstDay = new Date(y, m - 1, 1).getDay();
  const daysInMonth = new Date(y, m, 0).getDate();
  const dayMap = Object.fromEntries(cal.days.map((x) => [x.date, x]));

  let cells = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"].map((w) => `<div class="cal-head">${w}</div>`).join("");
  for (let i = 0; i < firstDay; i++) cells += `<div></div>`;
  for (let d = 1; d <= daysInMonth; d++) {
    const iso = `${cal.month}-${String(d).padStart(2, "0")}`;
    const info = dayMap[iso];
    cells += `<div class="cal-day ${state.selectedDiaryDate === iso ? "selected" : ""}" data-diary-date="${iso}"><strong>${d}</strong><small>${info ? `${info.plays} plays` : "—"}</small></div>`;
  }

  document.getElementById("uDiaryContent").innerHTML = `
    <div class="card">
      <h3>${esc(cal.month)} (${fmtNum(cal.total_plays)} plays)</h3>
      <div class="calendar-grid">${cells}</div>
    </div>
    <div class="card" id="diaryDayDetail">
      <p class="muted">Click any day on the calendar to inspect your Listening Diary entry.</p>
    </div>
  `;

  document.querySelectorAll("[data-diary-date]").forEach((el) => {
    el.addEventListener("click", () => loadDiaryDay(el.dataset.diaryDate));
  });

  if (cal.days.length && !state.selectedDiaryDate) {
    loadDiaryDay(cal.days[cal.days.length - 1].date);
  } else if (state.selectedDiaryDate) {
    loadDiaryDay(state.selectedDiaryDate);
  }
}

async function loadDiaryDay(dateStr) {
  state.selectedDiaryDate = dateStr;
  document.querySelectorAll("[data-diary-date]").forEach((el) => {
    el.classList.toggle("selected", el.dataset.diaryDate === dateStr);
  });
  const res = await fetch(`/api/diary/${dateStr}?tz_offset=${state.tzOffset}`);
  if (!res.ok) return;
  const day = await res.json();
  document.getElementById("diaryDayDetail").innerHTML = `
    <h3>${esc(day.date)} · ${fmtNum(day.total_plays)} plays</h3>
    <p class="muted">Top Artist: <strong>${day.top_artist ? `${esc(day.top_artist[0])} (${day.top_artist[1]})` : "—"}</strong> · Genre: <strong>${esc(day.dominant_genre)}</strong> · vs Archive Avg (${day.archive_avg_plays_per_active_day}/day): <strong>${day.vs_avg_delta >= 0 ? "+" : ""}${day.vs_avg_delta}</strong></p>
    <div class="rank-list" style="max-height:380px;overflow-y:auto;margin-top:12px;">
      ${day.timeline.map((t, idx) => `
        <div class="rank-row">
          <div class="rank-num" style="font-size:0.74rem;">${esc(t.time_local.slice(0, 5))}</div>
          <img class="rank-img" src="${esc(t.album_image_url || fallbackAvatar(t.track))}" alt=""/>
          <div class="rank-info"><strong>${esc(t.track)}</strong><span>${esc(t.artist)} · ${esc(t.album)}</span></div>
          <div class="rank-right"><button class="btn-mini diary-play-btn" data-d-idx="${idx}">▶</button></div>
        </div>
      `).join("") || `<p class="muted">No listening recorded on this day.</p>`}
    </div>
  `;
  document.querySelectorAll(".diary-play-btn").forEach((btn) => {
    btn.onclick = () => playTrack(day.timeline[Number(btn.dataset.dIdx)]);
  });
}

/* =========================================================
   PODCASTS, SEARCH, ENTITY DETAIL, UPLOADS
   ========================================================= */
async function loadPodcasts() {
  const q = buildQueryParams();
  const res = await fetch(`/api/podcasts?${q.toString()}`);
  if (!res.ok) return;
  const p = await res.json();
  document.getElementById("uPodcastsContent").innerHTML = `
    <div class="card span-2">
      <div class="stat-tiles">
        <div class="stat-tile"><span>Total Podcast Hours</span><strong>${p.total_podcast_hours}h</strong></div>
        <div class="stat-tile"><span>Episodes</span><strong>${fmtNum(p.episodes_listened)}</strong></div>
        <div class="stat-tile"><span>Unique Shows</span><strong>${fmtNum(p.unique_shows)}</strong></div>
      </div>
    </div>
    <div class="card span-2">
      <h3>Top Shows</h3>
      ${p.top_shows.map((s) => `<p class="muted">${esc(s.show)} — <strong>${s.plays}</strong></p>`).join("") || `<p class="muted">No podcast episodes recorded in this window.</p>`}
    </div>
  `;
}

async function runSearch() {
  const q = document.getElementById("uSearchInput").value.trim();
  if (!q) return;
  const res = await fetch(`/api/search?q=${encodeURIComponent(q)}`);
  if (!res.ok) return;
  const data = await res.json();
  document.getElementById("uSearchResults").innerHTML = [
    ...data.music.map((m, idx) => `
      <div class="rank-row">
        <div class="rank-num">♪</div>
        <img class="rank-img" src="${esc(m.album_image_url || fallbackAvatar(m.track))}" alt=""/>
        <div class="rank-info"><strong>${esc(m.track)}</strong><span>${esc(m.artist)} · ${esc(m.album)} · ${esc(m.played_at.slice(0, 16))}</span></div>
        <div class="rank-right"><button class="btn-mini search-play-btn" data-s-idx="${idx}">▶</button></div>
      </div>`),
    ...data.podcasts.map((p) => `<div class="rank-row"><div>🎙</div><div></div><div class="rank-info"><strong>${esc(p.episode)}</strong><span>${esc(p.show)} · ${esc(p.played_at.slice(0, 16))}</span></div><div></div></div>`),
  ].join("") || `<p class="muted">No matches found.</p>`;

  document.querySelectorAll(".search-play-btn").forEach((btn) => {
    btn.onclick = () => playTrack(data.music[Number(btn.dataset.sIdx)]);
  });
}

async function openEntityModal(kind, q) {
  const res = await fetch(`/api/entity/${kind}?q=${encodeURIComponent(q)}&tz_offset=${state.tzOffset}`);
  if (!res.ok) return;
  const d = await res.json();
  if (!d.found) return;
  document.getElementById("entityModalBody").innerHTML = `
    <div style="display:flex;gap:18px;align-items:center;margin-bottom:16px;">
      <img src="${esc(d.image_url || fallbackAvatar(d.name))}" style="width:92px;height:92px;border-radius:18px;object-fit:cover;" alt=""/>
      <div>
        <span class="eyebrow">${esc(d.kind.toUpperCase())}</span>
        <h3>${esc(d.name)}</h3>
        <p class="muted">${esc(d.subtitle)} · <strong>${fmtNum(d.plays)}</strong> total archive plays</p>
        <p class="muted">First: ${esc(d.first_played)} · Last: ${esc(d.last_played)}</p>
      </div>
    </div>
    <h4>Top Tracks</h4>
    ${d.top_tracks.map((t) => `<p class="muted">• <strong>${esc(t.track)}</strong> (${t.plays})</p>`).join("")}
  `;
  document.getElementById("entityModal").classList.remove("hidden");
}

async function uploadDatabaseFile(file) {
  if (!file) return;
  showToast(`Uploading ${file.name}…`, 5000);
  const res = await fetch(`/api/upload-db?filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    body: file,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    showToast(`Upload failed: ${err.detail}`, 5000);
    return;
  }
  const out = await res.json();
  showToast(`Loaded ${out.active_db} (${fmtNum(out.migration.listening_events_total)} plays)!`);
  await loadMeta();
  await loadAnalytics();
}

async function uploadJsonFiles(files) {
  if (!files || !files.length) return;
  let totalInserted = 0, totalSkipped = 0;
  for (const file of files) {
    const res = await fetch(`/api/import-json?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      body: file,
    });
    if (res.ok) {
      const r = await res.json();
      totalInserted += r.inserted || 0;
      totalSkipped += r.skipped || 0;
    }
  }
  const box = document.getElementById("importResultBox");
  if (box) box.textContent = `Imported ${fmtNum(totalInserted)} new plays (${fmtNum(totalSkipped)} duplicates skipped).`;
  showToast(`Imported +${fmtNum(totalInserted)} plays!`);
  await loadMeta();
  await loadAnalytics();
}

/* =========================================================
   MODE & NAVIGATION WIRING
   ========================================================= */
function switchMode(mode) {
  state.mode = mode;
  document.body.classList.toggle("mode-wrapped", mode === "wrapped");
  document.body.classList.toggle("mode-universe", mode === "universe");
  document.getElementById("btnModeWrapped").classList.toggle("active", mode === "wrapped");
  document.getElementById("btnModeUniverse").classList.toggle("active", mode === "universe");
  document.getElementById("wrappedExperience").classList.toggle("hidden", mode !== "wrapped");
  document.getElementById("universeExperience").classList.toggle("hidden", mode !== "universe");
}

function attachEvents() {
  document.getElementById("btnModeWrapped").onclick = () => switchMode("wrapped");
  document.getElementById("btnModeUniverse").onclick = () => switchMode("universe");

  document.getElementById("prevStoryBtn").onclick = () => {
    if (state.slideIndex > 0) {
      state.slideIndex -= 1;
      renderWrappedSlide();
    }
  };
  document.getElementById("nextStoryBtn").onclick = () => {
    if (state.slideIndex < SLIDE_TITLES.length - 1) {
      state.slideIndex += 1;
      renderWrappedSlide();
    }
  };
  window.addEventListener("keydown", (e) => {
    if (state.mode !== "wrapped" || e.target.tagName === "INPUT") return;
    if (e.key === "ArrowRight") document.getElementById("nextStoryBtn").click();
    if (e.key === "ArrowLeft") document.getElementById("prevStoryBtn").click();
  });

  document.getElementById("openChapterMenuBtn").onclick = () => document.getElementById("chapterDrawer").classList.remove("hidden");
  document.getElementById("closeChapterMenuBtn").onclick = () => document.getElementById("chapterDrawer").classList.add("hidden");
  document.getElementById("closeEntityModal").onclick = () => document.getElementById("entityModal").classList.add("hidden");
  document.getElementById("closeShareModal").onclick = () => document.getElementById("shareModal").classList.add("hidden");

  document.getElementById("globalWindowSelect").addEventListener("change", (e) => {
    const val = e.target.value;
    const custom = document.getElementById("customDateInputs");
    state.year = "";
    state.month = "";
    state.startDate = "";
    state.endDate = "";
    if (val === "custom") {
      custom.classList.remove("hidden");
      return;
    }
    custom.classList.add("hidden");
    if (val.startsWith("year:")) {
      state.year = val.split(":")[1];
      state.range = "all";
    } else {
      state.range = val;
    }
    loadAnalytics();
  });

  document.getElementById("applyCustomDates").onclick = () => {
    state.startDate = document.getElementById("startDateInput").value;
    state.endDate = document.getElementById("endDateInput").value;
    loadAnalytics();
  };

  document.getElementById("btnQuickUploadDb").onclick = () => document.getElementById("quickDbInput").click();
  document.getElementById("quickDbInput").addEventListener("change", (e) => uploadDatabaseFile(e.target.files[0]));
  document.getElementById("quickJsonInput").addEventListener("change", (e) => uploadJsonFiles(e.target.files));

  const dbZone = document.getElementById("dbDropZone");
  dbZone.onclick = () => document.getElementById("quickDbInput").click();
  dbZone.ondragover = (e) => { e.preventDefault(); dbZone.classList.add("dragover"); };
  dbZone.ondragleave = () => dbZone.classList.remove("dragover");
  dbZone.ondrop = (e) => { e.preventDefault(); dbZone.classList.remove("dragover"); uploadDatabaseFile(e.dataTransfer.files[0]); };

  const jsonZone = document.getElementById("jsonDropZone");
  jsonZone.onclick = () => document.getElementById("quickJsonInput").click();
  jsonZone.ondragover = (e) => { e.preventDefault(); jsonZone.classList.add("dragover"); };
  jsonZone.ondragleave = () => jsonZone.classList.remove("dragover");
  jsonZone.ondrop = (e) => { e.preventDefault(); jsonZone.classList.remove("dragover"); uploadJsonFiles(e.dataTransfer.files); };

  document.getElementById("btnResetDefaultDb").onclick = async () => {
    await fetch("/api/reset-db", { method: "POST" });
    showToast("Switched back to workspace spotify_wrapped.db");
    await loadMeta();
    await loadAnalytics();
  };

  document.getElementById("btnQuickEnrich").onclick = async () => {
    showToast("Fetching artist images, album covers & previews…", 6000);
    const res = await fetch("/api/enrich?start_date=2025-12-26", { method: "POST" });
    if (res.ok) {
      const r = await res.json();
      showToast(`Enriched ${r.artists_enriched} artists, ${r.albums_enriched} albums, ${r.previews_enriched} previews!`);
      await loadMeta();
      await loadAnalytics();
    }
  };

  document.getElementById("btnSyncSpotify").onclick = async () => {
    showToast("Syncing latest Spotify plays…", 4000);
    const res = await fetch("/api/sync", { method: "POST" });
    if (res.ok) {
      const r = await res.json();
      showToast(r.status === "success" ? `Synced +${r.tracks_added} tracks!` : `Sync error: ${r.error}`);
      await loadMeta();
      await loadAnalytics();
    }
  };

  document.querySelectorAll(".u-nav-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".u-nav-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      const target = btn.dataset.tab;
      state.universeTab = target;
      document.querySelectorAll(".u-tab").forEach((t) => t.classList.toggle("active", t.id === target));
      if (target === "u-diary") loadDiaryMonth(state.diaryMonth);
      if (target === "u-podcasts") loadPodcasts();
    });
  });

  document.querySelectorAll("[data-album-sort]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-album-sort]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      state.albumSort = btn.dataset.albumSort;
      renderUniverse();
    });
  });

  document.getElementById("diaryLoadMonthBtn").onclick = () => loadDiaryMonth(document.getElementById("diaryMonthInput").value);
  document.getElementById("uSearchBtn").onclick = runSearch;
  document.getElementById("uSearchInput").addEventListener("keydown", (e) => { if (e.key === "Enter") runSearch(); });
}

async function init() {
  attachEvents();
  await loadMeta();
  await loadAnalytics();
}

init();
