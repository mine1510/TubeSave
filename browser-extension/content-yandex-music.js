(() => {
  // A service-worker restart may inject us into an already open SPA tab.
  if (window.__tubeSaveYandexActive) return;
  window.__tubeSaveYandexActive = true;
  const PANEL_ID = "tubesave-ym-panel";
  const WRAP_ID = "tubesave-ym-panel-wrap";
  const PAGE_ID = "tubesave-ym-btn";
  const FLOAT_ID = "tubesave-ym-float";
  let panelWrap = null;
  let panelBtn = null;

  function trackIdFromText(text) {
    const m = String(text || "").match(/\/track\/(\d+)/i);
    return m ? m[1] : null;
  }

  function buildTrackUrl(trackId, albumId) {
    const origin = location.origin || "https://music.yandex.ru";
    if (albumId) {
      return `${origin}/album/${albumId}/track/${trackId}`;
    }
    return `${origin}/track/${trackId}`;
  }

  function normalizeTrackHref(href) {
    let parsed;
    try {
      parsed = new URL(href, location.origin);
    } catch {
      return null;
    }
    if (!/^(?:m\.)?music\.yandex\.(?:ru|com|by|kz|ua)$/i.test(parsed.hostname)) return null;
    const id = trackIdFromText(parsed.pathname + parsed.hash) ||
      ["trackId", "track_id", "track"].map((key) => parsed.searchParams.get(key))
        .find((value) => /^\d+$/.test(value || ""));
    if (!id) {
      return null;
    }
    const albumMatch = parsed.pathname.match(/\/album\/(\d+)/i);
    return buildTrackUrl(id, albumMatch ? albumMatch[1] : null);
  }

  function trackUrlFromLocation() {
    const href = location.href.split("?")[0].split("#")[0];
    const fromHref = normalizeTrackHref(href);
    if (fromHref) {
      return fromHref;
    }

    const hash = location.hash || "";
    const fromHash = normalizeTrackHref(hash);
    if (fromHash) {
      return fromHash;
    }

    const canonical = document.querySelector("link[rel='canonical']")?.href;
    if (canonical) {
      const fromCanonical = normalizeTrackHref(canonical);
      if (fromCanonical) {
        return fromCanonical;
      }
    }

    const params = new URLSearchParams(location.search || "");
    for (const key of ["trackId", "track_id", "track"]) {
      const raw = params.get(key);
      if (raw && /^\d+$/.test(raw)) {
        const albumRaw = params.get("albumId") || params.get("album_id") || params.get("album");
        const albumId = albumRaw && /^\d+$/.test(albumRaw) ? albumRaw : null;
        return buildTrackUrl(raw, albumId);
      }
    }

    const pathMatch = location.pathname.match(/\/(?:album\/(\d+)\/)?track\/(\d+)/i);
    if (pathMatch) {
      return buildTrackUrl(pathMatch[2], pathMatch[1] || null);
    }

    return null;
  }

  function trackFromPlayerLinks() {
    const roots = [findPlayerBar()].filter(Boolean);

    for (const root of roots) {
      const links = root.querySelectorAll("a[href*='/track/'], a[href*='trackId='], a[href*='track_id=']");
      for (const link of links) {
        const href = link.href || link.getAttribute("href") || "";
        const url = normalizeTrackHref(href);
        if (url) {
          return url;
        }
      }
    }

    const playingLink = document.querySelector(
      ".d-track_playing a[href*='/track/'], [aria-current='true'] a[href*='/track/']"
    );
    if (playingLink) {
      return normalizeTrackHref(playingLink.href || playingLink.getAttribute("href") || "");
    }

    return null;
  }

  function trackFromExternalApi() {
    // MAIN-world execution via the extension API is not blocked by page CSP.
    return chrome.runtime.sendMessage({ type: "tubesave-yandex-current-track" })
      .then((response) => response?.url ? normalizeTrackHref(response.url) : null)
      .catch(() => null);
  }

  function myWaveCornerOffset() {
    const bar = findPlayerBar();
    if (!bar) {
      return 20;
    }
    const rect = bar.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0 && rect.bottom >= window.innerHeight - 12) {
      return Math.max(20, Math.round(window.innerHeight - rect.top + 14));
    }
    return 20;
  }

  function applyCornerPosition(wrap) {
    wrap.style.position = "fixed";
    wrap.style.display = "flex";
    wrap.style.left = "auto";
    wrap.style.top = "auto";
    wrap.style.right = "20px";
    wrap.style.bottom = `${myWaveCornerOffset()}px`;
  }

  function applyAnchorPosition(wrap, anchor) {
    wrap.style.position = "fixed";
    wrap.style.right = "auto";
    wrap.style.bottom = "auto";
    wrap.style.display = "flex";
    wrap.style.left = `${Math.round(anchor.left)}px`;
    wrap.style.top = `${Math.round(anchor.top)}px`;
  }
  async function resolveTrackUrl() {
    const fromPlayer = trackFromPlayerLinks();
    if (fromPlayer) {
      return fromPlayer;
    }
    return await trackFromExternalApi() || trackUrlFromLocation();
  }

  function stylePanel(btn) {
    btn.id = PANEL_ID;
    btn.type = "button";
    btn.textContent = "↓";
    btn.title = "Скачать в TubeSave";
    btn.setAttribute("aria-label", "Скачать в TubeSave");
    Object.assign(btn.style, {
      display: "inline-flex",
      alignItems: "center",
      justifyContent: "center",
      flexShrink: "0",
      width: "36px",
      height: "36px",
      margin: "0",
      padding: "0",
      border: "none",
      borderRadius: "50%",
      cursor: "pointer",
      fontFamily: "YS Text, Arial, sans-serif",
      fontSize: "16px",
      fontWeight: "700",
      lineHeight: "1",
      color: "#fff",
      background: "#2F6FED",
      boxShadow: "0 2px 8px rgba(0,0,0,.35)",
      userSelect: "none",
      verticalAlign: "middle",
      pointerEvents: "auto",
      position: "relative",
      zIndex: "2147483647",
      touchAction: "manipulation",
    });
  }

  function createPanelWrap() {
    const wrap = document.createElement("div");
    wrap.id = WRAP_ID;
    Object.assign(wrap.style, {
      position: "fixed",
      zIndex: "2147483647",
      display: "none",
      alignItems: "center",
      justifyContent: "center",
      width: "36px",
      height: "36px",
      pointerEvents: "auto",
      margin: "0",
      padding: "0",
      border: "none",
      background: "transparent",
    });

    const btn = document.createElement("button");
    stylePanel(btn);
    btn.addEventListener("click", onClick, true);
    btn.addEventListener("mousedown", (ev) => ev.stopPropagation(), true);
    btn.addEventListener("pointerdown", (ev) => ev.stopPropagation(), true);
    wrap.appendChild(btn);
    document.documentElement.appendChild(wrap);
    panelWrap = wrap;
    panelBtn = btn;
    return wrap;
  }

  function findPanelAnchor() {
    const bar = findPlayerBar();
    if (!bar) {
      return null;
    }

    const barRect = bar.getBoundingClientRect();
    // Collection controls can sit inside a taller tooltip/actions wrapper.
    // Align to the playback row instead of that wrapper's top/height.
    const playback = Array.from(bar.querySelectorAll("button[aria-label], [role='button'][aria-label]"))
      .find((el) => {
        const label = el.getAttribute("aria-label") || "";
        const rect = el.getBoundingClientRect();
        return /^(?:пауза|воспроизвести|pause|play)(?:\s|$)/i.test(label) &&
          rect.width > 0 && rect.height > 0 && rect.top >= barRect.top && rect.bottom <= barRect.bottom;
      });
    const rowRect = playback ? playback.getBoundingClientRect() : barRect;
    const top = rowRect.top + (rowRect.height - 36) / 2;
    const rightControls = Array.from(
      bar.querySelectorAll("button[aria-label], [role='button'][aria-label]")
    )
      .filter((el) => {
        const label = (el.getAttribute("aria-label") || "").toLowerCase();
        if (!label) {
          return false;
        }
        return /текст|lyrics|lyric|слова|очеред|queue|громк|volume|настрой|setting|equaliz|эквал/i.test(
          label
        );
      })
      .filter((el) => {
        const rect = el.getBoundingClientRect();
        return rect.width > 0 && rect.height > 0 && rect.top >= barRect.top &&
          rect.bottom <= barRect.bottom && rect.left > barRect.left + barRect.width * 0.45;
      })
      .sort((a, b) => a.getBoundingClientRect().left - b.getBoundingClientRect().left);

    if (rightControls.length) {
      const target = rightControls[0];
      const rect = target.getBoundingClientRect();
      return {
        left: rect.left - 42,
        top,
      };
    }

    const host = findPanelActionsHost(bar);
    if (host) {
      const rect = host.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        return {
          left: rect.left - 42,
          top,
        };
      }
    }

    if (barRect.width > 0 && barRect.height > 0) {
      return {
        left: barRect.right - 196,
        top,
      };
    }
    return null;
  }

  function mountInPlayerRow() {
    const bar = findPlayerBar();
    if (!bar) return false;
    const barRect = bar.getBoundingClientRect();
    const rows = Array.from(bar.querySelectorAll("div, section, ul, nav"))
      .filter((el) => {
        if (el === panelWrap || panelWrap.contains(el)) return false;
        const rect = el.getBoundingClientRect();
        const css = getComputedStyle(el);
        return /^(?:inline-)?flex$/.test(css.display) && css.flexDirection === "row" &&
          rect.width >= 80 && rect.height >= 28 && rect.height <= 120 &&
          rect.left > barRect.left + barRect.width * 0.45 &&
          rect.top >= barRect.top && rect.bottom <= barRect.bottom &&
          el.querySelectorAll("button, [role='button']").length >= 2;
      })
      .sort((a, b) => a.getBoundingClientRect().width - b.getBoundingClientRect().width);
    const barCss = getComputedStyle(bar);
    const host = rows[0] || (/^(?:inline-)?flex$/.test(barCss.display) &&
      barCss.flexDirection === "row" ? bar : null);
    if (!host) return false;

    // Native flex layout handles zoom, transforms and page-specific offsets.
    // Viewport coordinates are only used for the floating fallback.
    if (panelWrap.parentElement !== host) host.insertBefore(panelWrap, host.firstChild);
    Object.assign(panelWrap.style, {
      position: "static", inset: "auto", left: "auto", top: "auto", right: "auto", bottom: "auto",
      transform: "none", display: "inline-flex", alignSelf: "center", flex: "0 0 36px",
      width: "36px", height: "36px", margin: "0 6px", padding: "0", boxSizing: "border-box",
    });
    for (const [key, value] of Object.entries({
      position: "static", top: "auto", left: "auto", right: "auto", bottom: "auto",
      transform: "none", translate: "none", margin: "0", "align-self": "center",
    })) panelBtn.style.setProperty(key, value, "important");
    return true;
  }

  function positionPanelWrap() {
    if (!panelWrap) {
      return false;
    }
    if (mountInPlayerRow()) return true;
    if (panelWrap.parentElement !== document.documentElement) {
      document.documentElement.appendChild(panelWrap);
    }
    panelWrap.style.margin = "0";
    panelWrap.style.flex = "none";
    const anchor = findPanelAnchor();
    if (!anchor || anchor.left < 0 || anchor.top < 0 ||
        anchor.left + 36 > window.innerWidth || anchor.top + 36 > window.innerHeight) {
      applyCornerPosition(panelWrap);
      return true;
    }
    applyAnchorPosition(panelWrap, anchor);
    return true;
  }

  function removeLegacyPanelNodes() {
    document.querySelectorAll(`#${PANEL_ID}`).forEach((node) => {
      if (!panelWrap || !panelWrap.contains(node)) {
        node.remove();
      }
    });
  }

  function styleInline(btn) {
    btn.id = PAGE_ID;
    btn.type = "button";
    btn.textContent = "TubeSave";
    btn.title = "Скачать трек в TubeSave (аудио)";
    Object.assign(btn.style, {
      display: "inline-flex",
      alignItems: "center",
      justifyContent: "center",
      height: "32px",
      padding: "0 12px",
      marginLeft: "8px",
      border: "none",
      borderRadius: "16px",
      cursor: "pointer",
      fontFamily: "YS Text, Arial, sans-serif",
      fontSize: "13px",
      fontWeight: "500",
      color: "#fff",
      background: "#2F6FED",
      whiteSpace: "nowrap",
      userSelect: "none",
      zIndex: "9999",
    });
  }

  function styleFloat(btn) {
    btn.id = FLOAT_ID;
    btn.type = "button";
    btn.textContent = "↓ Музыка";
    btn.title = "Скачать текущий трек в TubeSave";
    Object.assign(btn.style, {
      position: "fixed",
      right: "18px",
      bottom: "110px",
      zIndex: "2147483646",
      height: "44px",
      padding: "0 16px",
      border: "none",
      borderRadius: "22px",
      cursor: "pointer",
      fontFamily: "YS Text, Arial, sans-serif",
      fontSize: "14px",
      fontWeight: "600",
      color: "#fff",
      background: "#2F6FED",
      boxShadow: "0 8px 24px rgba(0,0,0,.28)",
      userSelect: "none",
    });
  }

  function flash(btn, text, bg) {
    const prev = btn.dataset.tsLabel || btn.textContent;
    const prevBg = btn.dataset.tsBg || btn.style.background;
    btn.dataset.tsLabel = prev;
    btn.dataset.tsBg = prevBg;
    btn.textContent = text;
    btn.style.background = bg;
    if (btn.id === PANEL_ID) {
      btn.style.width = text.length > 1 ? "auto" : "36px";
      btn.style.padding = text.length > 1 ? "0 10px" : "0";
      btn.style.borderRadius = text.length > 1 ? "18px" : "50%";
      btn.style.fontSize = text.length > 1 ? "11px" : "16px";
    }
    setTimeout(() => {
      btn.textContent = prev;
      btn.style.background = prevBg;
      if (btn.id === PANEL_ID) {
        btn.style.width = "36px";
        btn.style.padding = "0";
        btn.style.borderRadius = "50%";
        btn.style.fontSize = "16px";
      }
    }, 1400);
  }

  async function onClick(ev) {
    ev.preventDefault();
    ev.stopPropagation();
    const btn = ev.currentTarget;
    btn.disabled = true;
    try {
      const url = btn.id === PAGE_ID
        ? trackUrlFromLocation() || await resolveTrackUrl()
        : await resolveTrackUrl();
      if (!url) throw new Error("Не найден текущий трек. Запустите трек в плеере или откройте его страницу.");
      const protocolFired = Boolean(window.TubeSaveLaunchProtocol?.(url, true, "best"));
      flash(btn, "…", "#C45C26");
      const response = await chrome.runtime.sendMessage({
        type: "tubesave-download",
        url,
        audio_only: true,
        protocol_fired: protocolFired,
      });
      if (response && response.ok) {
        flash(btn, "✓", "#1B7F4B");
      } else {
        btn.title = response?.error || "TubeSave не ответил. Откройте приложение и повторите.";
        flash(btn, "!", "#B00020");
        console.warn(response && response.error);
      }
    } catch (err) {
      const error = String(err?.message || err);
      btn.title = /context invalidated|receiving end does not exist/i.test(error)
        ? "Расширение обновилось. Перезагрузите вкладку Яндекс.Музыки."
        : error;
      flash(btn, "!", "#B00020");
      console.warn(err);
    } finally {
      btn.disabled = false;
    }
  }

  function findPlayerBar() {
    const bars = document.querySelectorAll(
      "[class*='PlayerBarDesktop'], [class*='PlayerBar_root'], [class*='PlayerBar'][class*='root'], " +
      "[class*='player-bar'], [data-testid='player-bar'], [data-testid='player'], [class*='player-controls']"
    );
    return Array.from(bars).filter((bar) => {
      const rect = bar.getBoundingClientRect();
      // The broad legacy class selector also matches a full-width progress strip.
      // Its 4px height centers a 36px button ABOVE the real 90px playback row.
      // It can even be wider than the bar, so sorting by width alone picks it.
      return rect.width >= 160 && rect.height >= 40 && rect.bottom > 0 && rect.top < window.innerHeight;
    }).sort((a, b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0] || null;
  }

  function findPanelActionsHost(bar) {
    if (!bar) {
      return null;
    }

    const byAria = Array.from(
      bar.querySelectorAll(
        "button[aria-label], a[aria-label], [role='button'][aria-label]"
      )
    ).filter((el) => {
      const label = (el.getAttribute("aria-label") || "").toLowerCase();
      return /текст|lyrics|очеред|queue|громк|volume|скач|download|настрой|setting|equaliz|эквал/i.test(
        label
      );
    });

    if (byAria.length) {
      const parent = byAria[0].parentElement;
      if (parent) {
        return parent;
      }
    }

    const candidates = Array.from(
      bar.querySelectorAll("div, section, ul, nav")
    ).filter((el) => {
      if (el.closest(`#${PANEL_ID}`)) {
        return false;
      }
      if (panelWrap && (el === panelWrap || panelWrap.contains(el))) return false;
      const buttons = el.querySelectorAll("button, [role='button'], a");
      if (buttons.length < 2 || buttons.length > 10) {
        return false;
      }
      const rect = el.getBoundingClientRect();
      if (rect.width < 80 || rect.height < 28 || rect.height > 90) {
        return false;
      }
      // Prefer right half of the bar.
      const barRect = bar.getBoundingClientRect();
      return rect.left > barRect.left + barRect.width * 0.45;
    });

    candidates.sort((a, b) => {
      const ar = a.getBoundingClientRect();
      const br = b.getBoundingClientRect();
      return br.left - ar.left || a.querySelectorAll("button").length - b.querySelectorAll("button").length;
    });

    return candidates[0] || null;
  }

  function findPageHost() {
    return (
      document.querySelector(".page-track__actions") ||
      document.querySelector("[class*='TrackPage'][class*='Actions'], [class*='TrackPage'] [class*='Actions']") ||
      document.querySelector(".sidebar-track__actions") ||
      document.querySelector(".entity-actions") ||
      document.querySelector(".d-track__actions") ||
      null
    );
  }

  function ensurePanelButton() {
    removeLegacyPanelNodes();
    if (!panelWrap || !panelWrap.isConnected) {
      createPanelWrap();
    }
    return positionPanelWrap();
  }

  function ensurePageButton() {
    if (!trackUrlFromLocation()) return;
    const host = findPageHost();
    if (!host || document.getElementById(PAGE_ID)) {
      return;
    }
    const btn = document.createElement("button");
    styleInline(btn);
    btn.addEventListener("click", onClick);
    host.appendChild(btn);
  }

  function ensureFloatFallback(needFloat) {
    const existing = document.getElementById(FLOAT_ID);
    if (!needFloat) {
      existing?.remove();
      return;
    }
    if (existing) {
      return;
    }
    const fab = document.createElement("button");
    styleFloat(fab);
    fab.addEventListener("click", onClick);
    document.documentElement.appendChild(fab);
  }

  function ensureButtons() {
    const onPanel = ensurePanelButton();
    ensurePageButton();
    ensureFloatFallback(!onPanel);
  }

  ensureButtons();
  let scheduled = false;
  function scheduleButtons() {
    if (scheduled) return;
    scheduled = true;
    requestAnimationFrame(() => {
      scheduled = false;
      ensureButtons();
    });
  }
  const observer = new MutationObserver(scheduleButtons);
  observer.observe(document.documentElement, { childList: true, subtree: true });

  window.addEventListener("scroll", () => positionPanelWrap(), true);
  window.addEventListener("resize", () => positionPanelWrap());
  // Also recreate removed controls after a SPA render or a sleeping tab resumes.
  setInterval(scheduleButtons, 1000);
  document.addEventListener("visibilitychange", scheduleButtons);
  chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
    if (message?.type !== "tubesave-yandex-resolve") return false;
    resolveTrackUrl().then((url) => sendResponse({ url })).catch(() => sendResponse({ url: null }));
    return true;
  });

  let lastHref = location.href;
  setInterval(() => {
    if (location.href !== lastHref) {
      lastHref = location.href;
      document.getElementById(PAGE_ID)?.remove();
      ensureButtons();
    }
  }, 700);
})();
