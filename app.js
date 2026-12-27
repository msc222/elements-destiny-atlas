(function () {
  'use strict';

  const CELL = 32;
  const CHUNK = 1024;
  const MAX_CHUNKS = 160;
  const MAX_CACHED_MAPS = 16;
  const LAYER_STORAGE_KEY = 'ed-atlas-layers-v2';
  const VIEW_STORAGE_KEY = 'ed-atlas-views-v1';
  const SIDEBAR_STORAGE_KEY = 'ed-atlas-sidebar-hidden';
  // 版本与作者：页面标题、侧栏、状态栏都从这里取，更新版本只改这一处
  const APP_VERSION = '1.07';
  const APP_AUTHOR = 'msc2';
  const DEFAULT_LAYERS = {
    propsMap: true,
    chests: true,
    saves: true,
    npc: false,
    npcPassive: false,
    enemies: false,
    overlay: false,
    blockers: true,
    teleports: true,
    storyTeleports: false,
    ceiling: false,
    propsOther: false,
    hidden: false,
    collisionTiles: false,
    grid: false
  };

  // 通道：贴图按通道分别预渲染成分块缓存，图层开关只需决定画哪些通道
  const CHANNEL = { map: 0, overlay: 1, ceiling: 2, hidden: 3, collision: 4, propsOther: 5, blockers: 6, propsMap: 7, propsNpc: 8, propsChest: 9, propsSave: 10, propsEnemy: 11, propsOverlay: 12, propsNpcPassive: 13, propsBack: 14 };
  const CHANNEL_COUNT = 15;
  const CHANNEL_ORDER = [CHANNEL.propsBack, CHANNEL.map, CHANNEL.propsMap, CHANNEL.propsOther, CHANNEL.propsNpc, CHANNEL.propsNpcPassive, CHANNEL.propsEnemy, CHANNEL.propsChest, CHANNEL.propsSave, CHANNEL.overlay, CHANNEL.propsOverlay, CHANNEL.ceiling, CHANNEL.hidden, CHANNEL.collision, CHANNEL.blockers];
  // 物件类别编号（提取器输出）-> 通道：0 地图装饰、1 其它、2 NPC、3 宝箱、4 存档点、5 敌人、6 氛围覆盖图、7 不交互的 NPC、8 画在地面之下的背景大图
  const PROP_CHANNEL = [CHANNEL.propsMap, CHANNEL.propsOther, CHANNEL.propsNpc, CHANNEL.propsChest, CHANNEL.propsSave, CHANNEL.propsEnemy, CHANNEL.propsOverlay, CHANNEL.propsNpcPassive, CHANNEL.propsBack];
  const CHANNEL_LAYER = {};
  CHANNEL_LAYER[CHANNEL.overlay] = 'overlay';
  CHANNEL_LAYER[CHANNEL.ceiling] = 'ceiling';
  CHANNEL_LAYER[CHANNEL.hidden] = 'hidden';
  CHANNEL_LAYER[CHANNEL.collision] = 'collisionTiles';
  CHANNEL_LAYER[CHANNEL.propsOther] = 'propsOther';
  CHANNEL_LAYER[CHANNEL.blockers] = 'blockers';
  CHANNEL_LAYER[CHANNEL.propsMap] = 'propsMap';
  CHANNEL_LAYER[CHANNEL.propsNpc] = 'npc';
  CHANNEL_LAYER[CHANNEL.propsNpcPassive] = 'npcPassive';
  CHANNEL_LAYER[CHANNEL.propsChest] = 'chests';
  CHANNEL_LAYER[CHANNEL.propsSave] = 'saves';
  CHANNEL_LAYER[CHANNEL.propsEnemy] = 'enemies';
  CHANNEL_LAYER[CHANNEL.propsOverlay] = 'overlay';
  CHANNEL_LAYER[CHANNEL.propsBack] = 'propsMap';

  // 兴趣点样式与所属图层
  const POI_STYLE = {
    save: { color: '#4fa3ff', layer: 'saves', shape: 'diamond' },
    fastTravel: { color: '#b678ff', layer: 'saves', shape: 'diamond' },
    chest: { color: '#ffc94a', layer: 'chests', shape: 'square' },
    npc: { color: '#ffffff', layer: 'npc', shape: 'circle' },
    npcPassive: { color: '#9aa4b2', layer: 'npcPassive', shape: 'circle' },
    enemy: { color: '#ff5a5a', layer: 'enemies', shape: 'circle' }
  };

  const state = {
    index: null,
    atlas: null,
    loc: null,
    sheets: [],
    byId: new Map(),
    mapCache: new Map(),
    currentId: null,
    map: null,
    loadToken: 0,
    view: { x: 0, y: 0, scale: 1 },
    layers: loadLayers(),
    filter: '',
    hover: null,
    landing: null,
    highlightTo: null,
    highlightUntil: 0,
    drag: null,
    views: loadViews()
  };

  const chunkCache = [];
  for (let i = 0; i < CHANNEL_COUNT; i++) {
    chunkCache.push(new Map());
  }
  let chunkTotal = 0;
  let pendingMapResolve = null;
  let renderQueued = false;

  const canvas = document.getElementById('mapCanvas');
  const ctx = canvas.getContext('2d');
  const wrap = document.getElementById('canvasWrap');
  const tooltip = document.getElementById('tooltip');
  const loadingEl = document.getElementById('loading');

  // ---------- 多语言 ----------
  // 界面文案与数据里的固定词（存档点/宝箱等）都放这里；游戏名称类文本走 data/loc.js 按需查表
  const LANG_STORAGE_KEY = 'ed-atlas-lang';
  const I18N = {
    zh: {
      atlas: '地图册',
      searchPh: '搜索地名：中文 / 德文 / 文件名',
      prev: '← 上一张', prevTitle: '上一张（←）',
      next: '下一张 →', nextTitle: '下一张（→）',
      fit: '适应窗口', fitTitle: '适应窗口（F）',
      full: '原始大小', fullTitle: '原始大小（1）',
      sidebarBtnTitle: '显示/隐藏列表', sidebarHandleTitle: '收起地图列表',
      linksOut: '可通往', linksIn: '来自',
      hint: '滚轮缩放 · 拖动平移 · 点击传送点跳转',
      layers: '图层',
      layerPropsMap: '物件（树木、桥、家具等）',
      layerChests: '宝箱',
      layerSaves: '存档点 / 快速旅行点',
      layerNpc: 'NPC',
      layerNpcPassive: '不交互的 NPC',
      layerEnemies: '敌人',
      layerOverlay: '氛围特效（雾、光影覆盖）',
      layerBlockers: '不可通行的格子',
      layerTeleports: '传送点',
      layerStoryTeleports: '剧情传送',
      layerCeiling: '天花板 / 上层墙体',
      layerPropsOther: '采集点与剧情物件',
      layerHidden: '游戏里隐藏的图层',
      layerCollisionTiles: '碰撞层的贴图',
      layerGrid: '网格线',
      loading: '加载地图数据中…',
      loadingFail: '数据加载失败',
      noMaps: '没有地图数据',
      creditBy: '制作',
      cellShort: '格', worldCoord: '游戏坐标', sizeCells: ' 格',
      npcPrefix: 'NPC：', passiveNpc: '不交互的 NPC', npc: 'NPC',
      enemy: '敌人', enemyMore: ' 等',
      chestPrefix: '宝箱：', chest: '宝箱',
      contents: '内容：', contentsEmpty: '内容：空',
      originalName: '对象原名：',
      interior: '室内', exterior: '室外',
      deName: '德文：', zhName: '中文：',
      unknownTarget: '未能识别的目标', unknownMap: '未能识别的目标地图',
      unknownTargets: '未能识别的目标 ×', unknownDesc: '这些传送的目标地图不在地址簿中，可能是后期新增的地图',
      noTeleports: '无传送点', noSource: '暂无记录',
      walkSuffix: '（步行连接）', storySuffix: '（剧情传送）',
      walkLink: '步行连接', storyTeleport: '剧情传送', teleport: '传送',
      landing: '落点坐标', clickGo: '点击前往', clickBack: '点击查看来源地图',
      savePoint: '存档点', fastTravelPoint: '快速旅行点', walkLinkName: '步行连接'
    },
    en: {
      atlas: 'Atlas',
      searchPh: 'Search places: English / German / file name',
      prev: '← Prev', prevTitle: 'Previous map (←)',
      next: 'Next →', nextTitle: 'Next map (→)',
      fit: 'Fit window', fitTitle: 'Fit window (F)',
      full: 'Actual size', fullTitle: 'Actual size (1)',
      sidebarBtnTitle: 'Show/hide list', sidebarHandleTitle: 'Collapse map list',
      linksOut: 'Leads to', linksIn: 'Coming from',
      hint: 'Wheel to zoom · drag to pan · click a teleport to jump',
      layers: 'Layers',
      layerPropsMap: 'Props (trees, bridges, furniture…)',
      layerChests: 'Chests',
      layerSaves: 'Save / fast travel points',
      layerNpc: 'NPCs',
      layerNpcPassive: 'Non-interactive NPCs',
      layerEnemies: 'Enemies',
      layerOverlay: 'Ambient effects (fog, light)',
      layerBlockers: 'Impassable cells',
      layerTeleports: 'Teleports',
      layerStoryTeleports: 'Story teleports',
      layerCeiling: 'Ceiling / upper walls',
      layerPropsOther: 'Gathering spots & story props',
      layerHidden: 'Layers hidden in-game',
      layerCollisionTiles: 'Collision layer tiles',
      layerGrid: 'Grid lines',
      loading: 'Loading map data…',
      loadingFail: 'Failed to load data',
      noMaps: 'No map data',
      creditBy: 'by',
      cellShort: 'Cell', worldCoord: 'Game coords', sizeCells: ' cells',
      npcPrefix: 'NPC: ', passiveNpc: 'Non-interactive NPC', npc: 'NPC',
      enemy: 'Enemy', enemyMore: ' et al.',
      chestPrefix: 'Chest: ', chest: 'Chest',
      contents: 'Contents: ', contentsEmpty: 'Contents: empty',
      originalName: 'Object name: ',
      interior: 'Indoor', exterior: 'Outdoor',
      deName: 'German: ', zhName: 'Chinese: ',
      unknownTarget: 'Unknown destination', unknownMap: 'Unknown destination map',
      unknownTargets: 'Unknown destinations ×', unknownDesc: 'The destination of these teleports is not in the address book; they may be maps added in a later update',
      noTeleports: 'No teleports', noSource: 'No records',
      walkSuffix: ' (on foot)', storySuffix: ' (story)',
      walkLink: 'Walking link', storyTeleport: 'Story teleport', teleport: 'Teleport',
      landing: 'Landing position', clickGo: 'Click to travel', clickBack: 'Click to view source map',
      savePoint: 'Save point', fastTravelPoint: 'Fast travel point', walkLinkName: 'Walking link',
      // 数据里的固定词（键 = 中文原文）
      '宝箱': 'Chest', '存档点': 'Save point', '快速旅行点': 'Fast travel point', '敌人': 'Enemy', '步行连接': 'Walking link'
    },
    de: {
      atlas: 'Atlas',
      searchPh: 'Orte suchen: Deutsch / Chinesisch / Dateiname',
      prev: '← Zurück', prevTitle: 'Vorige Karte (←)',
      next: 'Weiter →', nextTitle: 'Nächste Karte (→)',
      fit: 'Einpassen', fitTitle: 'Fenster einpassen (F)',
      full: 'Originalgröße', fullTitle: 'Originalgröße (1)',
      sidebarBtnTitle: 'Liste ein-/ausblenden', sidebarHandleTitle: 'Kartenliste einklappen',
      linksOut: 'Führt zu', linksIn: 'Kommt von',
      hint: 'Zoom mit Mausrad · Ziehen zum Verschieben · Teleporter anklicken zum Springen',
      layers: 'Ebenen',
      layerPropsMap: 'Objekte (Bäume, Brücken, Möbel …)',
      layerChests: 'Truhen',
      layerSaves: 'Speicherpunkte / Schnellreisen',
      layerNpc: 'NPCs',
      layerNpcPassive: 'Nicht-interaktive NPCs',
      layerEnemies: 'Gegner',
      layerOverlay: 'Atmosphäre (Nebel, Licht)',
      layerBlockers: 'Unpassierbare Zellen',
      layerTeleports: 'Teleporter',
      layerStoryTeleports: 'Story-Teleporter',
      layerCeiling: 'Decke / obere Wände',
      layerPropsOther: 'Sammelpunkte & Story-Objekte',
      layerHidden: 'Im Spiel versteckte Ebenen',
      layerCollisionTiles: 'Kacheln der Kollisionsebene',
      layerGrid: 'Gitterlinien',
      loading: 'Kartendaten werden geladen…',
      loadingFail: 'Daten konnten nicht geladen werden',
      noMaps: 'Keine Kartendaten',
      creditBy: 'von',
      cellShort: 'Zelle', worldCoord: 'Spielkoordinaten', sizeCells: ' Zellen',
      npcPrefix: 'NPC: ', passiveNpc: 'Nicht-interaktiver NPC', npc: 'NPC',
      enemy: 'Gegner', enemyMore: ' u. a.',
      chestPrefix: 'Truhe: ', chest: 'Truhe',
      contents: 'Inhalt: ', contentsEmpty: 'Inhalt: leer',
      originalName: 'Objektname: ',
      interior: 'Innenbereich', exterior: 'Außenbereich',
      deName: 'Deutsch: ', zhName: 'Chinesisch: ',
      unknownTarget: 'Unbekanntes Ziel', unknownMap: 'Unbekanntes Ziel',
      unknownTargets: 'Unbekannte Ziele ×', unknownDesc: 'Das Ziel dieser Teleporter fehlt im Adressbuch, vermutlich später hinzugefügte Karten',
      noTeleports: 'Keine Teleporter', noSource: 'Keine Einträge',
      walkSuffix: ' (zu Fuß)', storySuffix: ' (Story)',
      walkLink: 'Fußweg', storyTeleport: 'Story-Teleporter', teleport: 'Teleporter',
      landing: 'Ankunftsposition', clickGo: 'Klicken zum Reisen', clickBack: 'Klicken, um die Herkunftskarte zu sehen',
      savePoint: 'Speicherpunkt', fastTravelPoint: 'Schnellreisepunkt', walkLinkName: 'Fußweg',
      // 数据里的固定词（键 = 中文原文）
      '宝箱': 'Truhe', '存档点': 'Speicherpunkt', '快速旅行点': 'Schnellreisepunkt', '敌人': 'Gegner', '步行连接': 'Fußweg'
    }
  };
  let lang = 'zh';

  // 界面固定文案（语义键）
  function t(key) {
    const table = I18N[lang] || I18N.zh;
    return table[key] !== undefined ? table[key] : I18N.zh[key];
  }

  // 单条游戏文本翻译：先查数据名称表（data/loc.js），再查界面表里的固定词；
  // 尾部带序号的变体（如"路人1"）剥掉数字按基础词翻译再拼回
  function lookupTr(text) {
    if (!text) {
      return null;
    }
    const entry = state.loc ? state.loc[text] : null;
    if (entry) {
      const value = entry[lang] || (lang === 'en' ? entry.de : entry.en);
      if (value) {
        return value;
      }
    }
    if (I18N[lang] && I18N[lang][text] !== undefined) {
      return I18N[lang][text];
    }
    return null;
  }

  function tr(text) {
    if (!text || lang === 'zh') {
      return text;
    }
    const hit = lookupTr(text);
    if (hit !== null) {
      return hit;
    }
    // 尾部带序号的变体（如"路人1"、"书4"）剥掉数字按基础词翻译再拼回
    const m = /^(.+?)(\d+)$/.exec(text);
    if (m && m[1]) {
      const base = lookupTr(m[1]);
      if (base !== null) {
        return base + ' ' + m[2];
      }
    }
    return text;
  }

  // 地图显示名：中文用 zhMap（手工翻译），英文用 enMap，德文用 deMap（文件名本身是德文）
  function mapName(entry) {
    if (!entry) {
      return '';
    }
    if (lang === 'en') {
      return entry.enMap || (entry.en ? entry.en + ' · ' + entry.file : entry.file);
    }
    if (lang === 'de') {
      return entry.deMap || entry.file;
    }
    return entry.zhMap || (entry.zh ? entry.zh + ' · ' + entry.file : entry.file);
  }

  // 地区名（侧栏分组标题的补充说明）
  function regionName(region) {
    if (lang === 'en') {
      return region.en || '';
    }
    if (lang === 'de') {
      return region.de || '';
    }
    return region.zh || '';
  }

  // 副标题/悬停里的参考名：中文模式看德文原名，其他语言看中文名
  function refName(entry) {
    if (!entry) {
      return null;
    }
    if (lang === 'de') {
      return entry.zh && entry.zh !== entry.de ? { label: t('zhName'), text: entry.zh } : null;
    }
    return entry.de && entry.de !== entry.zh ? { label: t('deName'), text: entry.de } : null;
  }

  // 把静态界面文案替换成当前语言（data-i18n* 属性标记的元素）
  function applyStaticI18n() {
    document.documentElement.lang = lang === 'zh' ? 'zh-CN' : lang;
    document.title = (lang === 'zh' ? 'Elements Destiny 地图册' : 'Elements Destiny Atlas') + ' v' + APP_VERSION;
    const creditEl = document.getElementById('appCredit');
    if (creditEl) {
      creditEl.textContent = 'v' + APP_VERSION + ' · ' + t('creditBy') + ' ' + APP_AUTHOR;
    }
    const versionEl = document.getElementById('versionInfo');
    if (versionEl) {
      versionEl.textContent = 'v' + APP_VERSION + ' · ' + APP_AUTHOR;
    }
    for (const el of document.querySelectorAll('[data-i18n]')) {
      el.textContent = t(el.dataset.i18n);
    }
    for (const el of document.querySelectorAll('[data-i18n-ph]')) {
      el.placeholder = t(el.dataset.i18nPh);
    }
    for (const el of document.querySelectorAll('[data-i18n-title]')) {
      el.title = t(el.dataset.i18nTitle);
    }
  }

  function setLang(next) {
    if (!I18N[next]) {
      return;
    }
    lang = next;
    try {
      localStorage.setItem(LANG_STORAGE_KEY, lang);
    } catch (e) {
      // 隐私模式下无法写入，本次会话内仍然有效
    }
    applyStaticI18n();
    tooltip.hidden = true;
    if (state.index) {
      if (state.currentId) {
        updateHeader();
      }
      updateLinks();
      buildSidebar();
    }
    requestRender();
  }

  function initLang() {
    let saved = null;
    try {
      saved = localStorage.getItem(LANG_STORAGE_KEY);
    } catch (e) {
      // 读取失败按默认语言处理
    }
    lang = I18N[saved] ? saved : 'zh';
    applyStaticI18n();
  }
  initLang();

  function loadLayers() {
    try {
      return Object.assign({}, DEFAULT_LAYERS, JSON.parse(localStorage.getItem(LAYER_STORAGE_KEY) || '{}'));
    } catch (e) {
      return Object.assign({}, DEFAULT_LAYERS);
    }
  }

  function saveLayers() {
    try {
      localStorage.setItem(LAYER_STORAGE_KEY, JSON.stringify(state.layers));
    } catch (e) {
      // 隐私模式下无法写入，忽略
    }
  }

  // ---------- 每张地图各自记住缩放和位置 ----------

  function loadViews() {
    try {
      return JSON.parse(localStorage.getItem(VIEW_STORAGE_KEY) || '{}') || {};
    } catch (e) {
      return {};
    }
  }

  let persistTimer = null;

  function persistViewsSoon() {
    // 拖动和缩放会连续触发，稍等片刻再写，避免频繁写入本地存储
    if (persistTimer !== null) {
      return;
    }
    persistTimer = setTimeout(function () {
      persistTimer = null;
      try {
        localStorage.setItem(VIEW_STORAGE_KEY, JSON.stringify(state.views));
      } catch (e) {
        // 存储已满或隐私模式：本次会话内仍然有效
      }
    }, 500);
  }

  function rememberView() {
    if (!state.map || !state.currentId) {
      return;
    }
    // 记的是可视区域中心（地图像素坐标），窗口或侧栏宽度变化后仍能对准同一处
    state.views[state.currentId] = {
      s: Math.round(state.view.scale * 1000) / 1000,
      x: Math.round((state.view.x + wrap.clientWidth / state.view.scale / 2) * 10) / 10,
      y: Math.round((state.view.y + wrap.clientHeight / state.view.scale / 2) * 10) / 10
    };
    persistViewsSoon();
  }

  function restoreView(id) {
    const map = state.map;
    const saved = state.views[id];
    if (!map || !saved || !(saved.s > 0)) {
      return false;
    }
    // 数据重新生成后像素坐标可能变化：中心必须落在这张地图附近才采用
    if (saved.x < -map.w * 0.5 || saved.x > map.w * 1.5 || saved.y < -map.h * 0.5 || saved.y > map.h * 1.5) {
      return false;
    }
    const fitScale = Math.min(wrap.clientWidth / map.w, wrap.clientHeight / map.h);
    state.view.scale = Math.min(8, Math.max(fitScale * 0.4, saved.s));
    state.view.x = saved.x - wrap.clientWidth / state.view.scale / 2;
    state.view.y = saved.y - wrap.clientHeight / state.view.scale / 2;
    updateZoomInfo();
    return true;
  }

  // ---------- 侧栏折叠 ----------

  function setSidebarHidden(hidden) {
    document.getElementById('sidebar').classList.toggle('collapsed', hidden);
    try {
      localStorage.setItem(SIDEBAR_STORAGE_KEY, hidden ? '1' : '0');
    } catch (e) {
      // 忽略存储失败
    }
  }

  function loadScript(src) {
    return new Promise((resolve, reject) => {
      const el = document.createElement('script');
      el.src = src;
      el.onload = resolve;
      el.onerror = () => reject(new Error('无法加载 ' + src));
      document.head.appendChild(el);
    });
  }

  function loadImage(src) {
    return new Promise((resolve, reject) => {
      const img = new Image();
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error('无法加载 ' + src));
      img.src = src;
    });
  }

  function loadMapData(id) {
    const entry = state.byId.get(id);
    return new Promise((resolve, reject) => {
      pendingMapResolve = resolve;
      const el = document.createElement('script');
      el.src = 'data/' + entry.f;
      el.onload = () => {
        if (pendingMapResolve) {
          pendingMapResolve = null;
          reject(new Error('地图数据为空：' + entry.f));
        }
      };
      el.onerror = () => {
        pendingMapResolve = null;
        reject(new Error('无法加载 ' + entry.f));
      };
      document.head.appendChild(el);
    });
  }

  // 由 data/*.js 调用的回调
  window.__edLoc = function (data) {
    state.loc = data;
  };

  window.__edIndex = function (data) {
    state.index = data;
    for (const m of data.maps) {
      state.byId.set(m.id, m);
    }
  };

  window.__edAtlas = function (data) {
    state.atlas = data;
  };

  window.__edMap = function (data) {
    const resolve = pendingMapResolve;
    pendingMapResolve = null;
    if (resolve) {
      resolve(data);
    }
  };

  // ---------- 数据分块 ----------

  function buildChunks(map) {
    const channels = [];
    for (let i = 0; i < CHANNEL_COUNT; i++) {
      channels.push(new Map());
    }
    const spriteSize = state.atlas.sprites;
    const push = function (channel, px, py, sid, flip, w, h, dw, dh) {
      const cx0 = Math.floor(px / CHUNK);
      const cy0 = Math.floor(py / CHUNK);
      const cx1 = Math.floor((px + w - 1) / CHUNK);
      const cy1 = Math.floor((py + h - 1) / CHUNK);
      for (let cy = cy0; cy <= cy1; cy++) {
        for (let cx = cx0; cx <= cx1; cx++) {
          const key = cx + ',' + cy;
          let list = channels[channel].get(key);
          if (!list) {
            list = [];
            channels[channel].set(key, list);
          }
          list.push(px, py, sid, flip, dw || 0, dh || 0);
        }
      }
    };
    for (const item of map.draw) {
      if (item[0] === 0) {
        const layer = map.layers[item[1]];
        const channel = CHANNEL[layer.k];
        const tiles = layer.t;
        const step = layer.s ? 5 : 3;
        for (let i = 0; i < tiles.length; i += step) {
          const sid = tiles[i + 2];
          const size = spriteSize[sid];
          const dw = step === 5 ? tiles[i + 3] : 0;
          const dh = step === 5 ? tiles[i + 4] : 0;
          push(channel, tiles[i], tiles[i + 1], sid, 0, dw || size[3], dh || size[4], dw, dh);
        }
      } else {
        const group = map.groups[item[1]];
        const channel = PROP_CHANNEL[group.r] === undefined ? CHANNEL.propsOther : PROP_CHANNEL[group.r];
        for (const prop of group.t) {
          const size = spriteSize[prop[2]];
          const dw = prop[4] || 0;
          const dh = prop[5] || 0;
          push(channel, prop[0], prop[1], prop[2], prop[3], dw || size[3], dh || size[4], dw, dh);
        }
      }
    }
    const blockers = map.blockers;
    for (let i = 0; i < blockers.length; i += 2) {
      push(CHANNEL.blockers, blockers[i], blockers[i + 1], -1, 0, CELL, CELL, 0, 0);
    }
    map.channels = channels;
  }

  function clearChunkCache() {
    for (const cache of chunkCache) {
      cache.clear();
    }
    chunkTotal = 0;
  }

  function renderChunk(channel, cx, cy) {
    const chunk = document.createElement('canvas');
    chunk.width = CHUNK;
    chunk.height = CHUNK;
    const c = chunk.getContext('2d');
    const list = state.map.channels[channel].get(cx + ',' + cy);
    if (list) {
      const ox = cx * CHUNK;
      const oy = cy * CHUNK;
      const sprites = state.atlas.sprites;
      for (let i = 0; i < list.length; i += 6) {
        const px = list[i] - ox;
        const py = list[i + 1] - oy;
        const sid = list[i + 2];
        if (sid < 0) {
          drawBlocker(c, px, py);
          continue;
        }
        const s = sprites[sid];
        const sheet = state.sheets[s[0]];
        const dw = list[i + 4] || s[3];
        const dh = list[i + 5] || s[4];
        c.imageSmoothingQuality = 'high';
        if (list[i + 3] & 3) {
          c.save();
          c.translate(px + (list[i + 3] & 1 ? dw : 0), py + (list[i + 3] & 2 ? dh : 0));
          c.scale(list[i + 3] & 1 ? -1 : 1, list[i + 3] & 2 ? -1 : 1);
          c.drawImage(sheet, s[1], s[2], s[3], s[4], 0, 0, dw, dh);
          c.restore();
        } else {
          c.drawImage(sheet, s[1], s[2], s[3], s[4], px, py, dw, dh);
        }
      }
    }
    return chunk;
  }

  function drawBlocker(c, px, py) {
    c.fillStyle = 'rgba(255, 70, 70, 0.30)';
    c.fillRect(px, py, CELL, CELL);
    c.strokeStyle = 'rgba(255, 110, 110, 0.55)';
    c.lineWidth = 1;
    c.strokeRect(px + 0.5, py + 0.5, CELL - 1, CELL - 1);
  }

  function getChunk(channel, cx, cy) {
    const cache = chunkCache[channel];
    const key = cx + ',' + cy;
    let chunk = cache.get(key);
    if (chunk) {
      cache.delete(key);
      cache.set(key, chunk);
      return chunk;
    }
    chunk = renderChunk(channel, cx, cy);
    cache.set(key, chunk);
    chunkTotal++;
    if (chunkTotal > MAX_CHUNKS) {
      evictChunks();
    }
    return chunk;
  }

  function evictChunks() {
    while (chunkTotal > MAX_CHUNKS * 0.8) {
      let removed = false;
      for (const cache of chunkCache) {
        const oldest = cache.keys().next();
        if (!oldest.done) {
          cache.delete(oldest.value);
          chunkTotal--;
          removed = true;
        }
        if (chunkTotal <= MAX_CHUNKS * 0.8) {
          break;
        }
      }
      if (!removed) {
        break;
      }
    }
  }

  // ---------- 渲染 ----------

  let lastWrapSize = null;

  function resizeCanvas() {
    const dpr = window.devicePixelRatio || 1;
    const w = wrap.clientWidth;
    const h = wrap.clientHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      if (lastWrapSize && state.map) {
        // 可视区域大小变了（窗口缩放、侧栏收起/展开）：平移视图，让地图的可视中心留在原处
        const scale = state.view.scale;
        state.view.x += (lastWrapSize[0] - w) / 2 / scale;
        state.view.y += (lastWrapSize[1] - h) / 2 / scale;
        rememberView();
      }
      lastWrapSize = [w, h];
      requestRender();
    }
  }

  function requestRender() {
    if (renderQueued) {
      return;
    }
    renderQueued = true;
    requestAnimationFrame(function () {
      renderQueued = false;
      render();
    });
  }

  function channelEnabled(channel) {
    const layer = CHANNEL_LAYER[channel];
    return layer ? state.layers[layer] : true;
  }

  function render() {
    const dpr = window.devicePixelRatio || 1;
    const w = wrap.clientWidth;
    const h = wrap.clientHeight;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = '#0a0c10';
    ctx.fillRect(0, 0, w, h);
    const map = state.map;
    if (!map) {
      return;
    }
    const scale = state.view.scale;
    const vx = state.view.x;
    const vy = state.view.y;
    ctx.imageSmoothingEnabled = scale < 1;
    ctx.fillStyle = '#151a23';
    ctx.fillRect(-vx * scale, -vy * scale, map.w * scale, map.h * scale);

    const colCount = Math.ceil(map.w / CHUNK);
    const rowCount = Math.ceil(map.h / CHUNK);
    const cx0 = Math.max(0, Math.floor(vx / CHUNK));
    const cy0 = Math.max(0, Math.floor(vy / CHUNK));
    const cx1 = Math.min(colCount - 1, Math.floor((vx + w / scale) / CHUNK));
    const cy1 = Math.min(rowCount - 1, Math.floor((vy + h / scale) / CHUNK));
    const size = CHUNK * scale;
    for (const channel of CHANNEL_ORDER) {
      if (!channelEnabled(channel)) {
        continue;
      }
      for (let cy = cy0; cy <= cy1; cy++) {
        for (let cx = cx0; cx <= cx1; cx++) {
          const chunk = getChunk(channel, cx, cy);
          ctx.drawImage(chunk, (cx * CHUNK - vx) * scale, (cy * CHUNK - vy) * scale, size, size);
        }
      }
    }
    if (state.layers.grid) {
      drawGrid(ctx, w, h);
    }
    drawTeleports(ctx, w, h);
    drawPois(ctx, w, h);
    const now = performance.now();
    if (state.landing && now < state.landing.until) {
      drawPulse(ctx, state.landing.x, state.landing.y, now, '#f0b64a');
    }
    if (now < state.highlightUntil || (state.landing && now < state.landing.until)) {
      requestRender();
    }
  }

  function toScreen(px, py) {
    return [(px - state.view.x) * state.view.scale, (py - state.view.y) * state.view.scale];
  }

  function drawGrid(ctx, w, h) {
    const scale = state.view.scale;
    let step = 1;
    while (step < 16 && CELL * step * scale < 7) {
      step *= 5;
    }
    if (CELL * step * scale < 7) {
      return;
    }
    const map = state.map;
    const vx = state.view.x;
    const vy = state.view.y;
    const pixels = CELL * step;
    const startX = Math.max(0, Math.floor(vx / pixels) * pixels);
    const startY = Math.max(0, Math.floor(vy / pixels) * pixels);
    ctx.lineWidth = 1;
    ctx.strokeStyle = step === 1 ? 'rgba(255,255,255,0.13)' : 'rgba(255,255,255,0.28)';
    ctx.beginPath();
    for (let px = startX; px <= Math.min(map.w, vx + w / scale); px += pixels) {
      const sx = Math.round((px - vx) * scale) + 0.5;
      ctx.moveTo(sx, Math.max(0, -vy * scale));
      ctx.lineTo(sx, Math.min(h, (map.h - vy) * scale));
    }
    for (let py = startY; py <= Math.min(map.h, vy + h / scale); py += pixels) {
      const sy = Math.round((py - vy) * scale) + 0.5;
      ctx.moveTo(Math.max(0, -vx * scale), sy);
      ctx.lineTo(Math.min(w, (map.w - vx) * scale), sy);
    }
    ctx.stroke();
  }

  function visibleTeleports() {
    const result = [];
    for (const t of state.map.teleports) {
      const isStory = t.s === 1;
      if (isStory ? state.layers.storyTeleports : state.layers.teleports) {
        result.push(t);
      }
    }
    return result;
  }

  function drawTeleports(ctx, w, h) {
    const scale = state.view.scale;
    const now = performance.now();
    ctx.font = '12px "Segoe UI", "Microsoft YaHei", sans-serif';
    ctx.textBaseline = 'middle';
    // 注意循环变量不能叫 t，会遮蔽全局翻译函数 t()
    for (const tp of visibleTeleports()) {
      const p = toScreen(tp.x, tp.y);
      if (p[0] < -60 || p[1] < -60 || p[0] > w + 60 || p[1] > h + 60) {
        continue;
      }
      const hot = state.hover === tp;
      const highlighted = state.highlightTo && tp.to === state.highlightTo && now < state.highlightUntil;
      if (highlighted) {
        drawPulse(ctx, tp.x, tp.y, now, '#f0b64a');
      }
      const isStory = tp.s === 1;
      const isWalk = tp.s === 2;
      const radius = hot || highlighted ? 9 : 6.5;
      ctx.beginPath();
      ctx.arc(p[0], p[1], radius, 0, Math.PI * 2);
      ctx.fillStyle = isStory ? 'rgba(196,134,255,0.9)' : isWalk ? 'rgba(158,214,106,0.95)' : 'rgba(79,209,197,0.95)';
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#0a0c10';
      ctx.stroke();
      if (isWalk) {
        // 步行连接：环外加开口弧线，区别于传送点
        ctx.beginPath();
        ctx.arc(p[0], p[1], radius + 3.5, -0.6, Math.PI + 0.6);
        ctx.strokeStyle = 'rgba(158,214,106,0.9)';
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      if (!tp.to) {
        ctx.beginPath();
        ctx.arc(p[0], p[1], radius + 3, 0, Math.PI * 2);
        ctx.strokeStyle = 'rgba(255,90,90,0.95)';
        ctx.stroke();
      }
      if (scale >= 0.3 || hot || highlighted) {
        const target = tp.to ? state.byId.get(tp.to) : null;
        const text = (isWalk ? '🚶 ' : '→ ') + (target ? mapName(target) : t('unknownTarget'));
        const tx = p[0] + radius + 5;
        const ty = p[1] - radius - 4;
        const width = ctx.measureText(text).width;
        ctx.fillStyle = hot || highlighted ? 'rgba(15,18,24,0.95)' : 'rgba(15,18,24,0.75)';
        ctx.fillRect(tx - 3, ty - 9, width + 6, 18);
        ctx.fillStyle = target ? (isStory ? '#d7b3ff' : isWalk ? '#d7ecb0' : '#bff5ef') : '#ff9a9a';
        ctx.fillText(text, tx, ty);
      }
    }
  }

  function visiblePois() {
    return (state.map.pois || []).filter(function (p) {
      return state.layers[POI_STYLE[p.k].layer];
    });
  }

  function markerLift() {
    // 兴趣点标记相对物件原点（脚底）向上抬的距离（屏幕像素）
    return Math.max(22, 34 * state.view.scale);
  }

  function drawPois(ctx, w, h) {
    const scale = state.view.scale;
    ctx.font = '12px "Segoe UI", "Microsoft YaHei", sans-serif';
    ctx.textBaseline = 'middle';
    for (const p of visiblePois()) {
      const pos = toScreen(p.x, p.y);
      // 标记画在物件头顶上方，避免盖住贴图
      const sx = pos[0];
      const sy = pos[1] - markerLift();
      if (sx < -60 || sy < -60 || sx > w + 60 || sy > h + 60) {
        continue;
      }
      const style = POI_STYLE[p.k];
      const hot = state.hover === p;
      const r = hot ? 8 : 6;
      ctx.beginPath();
      if (style.shape === 'diamond') {
        ctx.moveTo(sx, sy - r - 2);
        ctx.lineTo(sx + r + 2, sy);
        ctx.lineTo(sx, sy + r + 2);
        ctx.lineTo(sx - r - 2, sy);
        ctx.closePath();
      } else if (style.shape === 'square') {
        ctx.rect(sx - r, sy - r, r * 2, r * 2);
      } else {
        ctx.arc(sx, sy, r - 1, 0, Math.PI * 2);
      }
      ctx.fillStyle = style.color;
      ctx.fill();
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = '#0a0c10';
      ctx.stroke();
      if (scale >= 0.3 || hot) {
        let text = tr(p.n);
        if (p.k === 'npc' || p.k === 'npcPassive') {
          text = t('npcPrefix') + tr(p.n);
        } else if (p.k === 'enemy') {
          // 名字可能有很多种敌人，标签只显示等级和第一种，完整的放在悬停说明里
          const firstName = tr(p.n.split('、')[0]);
          text = (p.d ? p.d + ' ' : t('enemy') + ' ') + firstName + (p.n.includes('、') ? t('enemyMore') : '');
        } else if (p.k === 'chest' && p.d) {
          const detail = tr(p.d);
          text = t('chestPrefix') + (detail.length > 24 ? detail.slice(0, 24) + '…' : detail);
        }
        const tx = sx + r + 5;
        const width = ctx.measureText(text).width;
        ctx.fillStyle = hot ? 'rgba(15,18,24,0.95)' : 'rgba(15,18,24,0.72)';
        ctx.fillRect(tx - 3, sy - 9, width + 6, 18);
        ctx.fillStyle = style.color;
        ctx.fillText(text, tx, sy);
      }
    }
  }

  function drawPulse(ctx, mapX, mapY, now, color) {
    const p = toScreen(mapX, mapY);
    const phase = (now % 1100) / 1100;
    ctx.beginPath();
    ctx.arc(p[0], p[1], 10 + phase * 26, 0, Math.PI * 2);
    ctx.strokeStyle = color;
    ctx.globalAlpha = 1 - phase;
    ctx.lineWidth = 3;
    ctx.stroke();
    ctx.globalAlpha = 1;
  }

  // ---------- 视图 ----------

  // 原始大小：缩放到 100% 并居中（"原始大小"按钮与快捷键 1 共用）
  function showActualSize() {
    if (!state.map) {
      return;
    }
    centerOn(state.map.w / 2, state.map.h / 2, 1);
    requestRender();
  }

  function fitView() {
    const map = state.map;
    const w = wrap.clientWidth;
    const h = wrap.clientHeight;
    const scale = Math.min(w / map.w, h / map.h) * 0.96;
    state.view.scale = Math.min(scale, 3);
    state.view.x = (map.w - w / state.view.scale) / 2;
    state.view.y = (map.h - h / state.view.scale) / 2;
    updateZoomInfo();
    rememberView();
  }

  function zoomAt(sx, sy, factor) {
    const map = state.map;
    const minScale = Math.min(wrap.clientWidth / map.w, wrap.clientHeight / map.h) * 0.4;
    const next = Math.min(8, Math.max(minScale, state.view.scale * factor));
    const mx = state.view.x + sx / state.view.scale;
    const my = state.view.y + sy / state.view.scale;
    state.view.scale = next;
    state.view.x = mx - sx / next;
    state.view.y = my - sy / next;
    updateZoomInfo();
    rememberView();
    requestRender();
  }

  function centerOn(mapPx, mapPy, scale) {
    const w = wrap.clientWidth;
    const h = wrap.clientHeight;
    if (scale) {
      state.view.scale = scale;
    }
    state.view.x = mapPx - w / state.view.scale / 2;
    state.view.y = mapPy - h / state.view.scale / 2;
    updateZoomInfo();
    rememberView();
  }

  function updateZoomInfo() {
    document.getElementById('zoomInfo').textContent = Math.round(state.view.scale * 100) + '%';
  }

  // ---------- 地图切换 ----------

  async function showMap(id, focus) {
    const entry = state.byId.get(id);
    if (!entry) {
      return;
    }
    // 离开前记下当前地图的缩放和位置，切回来时原样恢复
    rememberView();
    const token = ++state.loadToken;
    let map = state.mapCache.get(id);
    if (!map) {
      loadingEl.hidden = false;
      try {
        map = await loadMapData(id);
      } catch (err) {
        if (token === state.loadToken) {
          loadingEl.hidden = false;
          loadingEl.textContent = String(err.message || err);
        }
        return;
      }
      if (token !== state.loadToken) {
        return;
      }
      state.mapCache.set(id, map);
      while (state.mapCache.size > MAX_CACHED_MAPS) {
        const oldest = state.mapCache.keys().next().value;
        state.mapCache.delete(oldest);
      }
    } else {
      state.mapCache.delete(id);
      state.mapCache.set(id, map);
    }
    loadingEl.hidden = true;
    loadingEl.textContent = t('loading');
    state.currentId = id;
    state.map = map;
    state.hover = null;
    state.landing = null;
    state.highlightTo = null;
    if (!map.channels) {
      buildChunks(map);
    }
    clearChunkCache();
    updateHeader();
    updateSidebarActive();
    updateLinks();
    updateHash();
    if (focus && typeof focus.tx === 'number' && !state.views[id]) {
      // 落点居中仅在第一次访问这张地图时生效（没有保存的视口）；
      // 已有保存视口时优先恢复，传送往返后仍回到用户之前拖放的位置
      const px = (focus.tx - map.x0) * CELL;
      const py = (map.y1 - focus.ty) * CELL;
      const base = state.view.scale;
      centerOn(px, py, Math.min(8, Math.max(base, 0.8)));
      state.landing = { x: px, y: py, until: performance.now() + 2600 };
    } else if (!restoreView(id)) {
      fitView();
    }
    if (focus && focus.highlightTo) {
      state.highlightTo = focus.highlightTo;
      state.highlightUntil = performance.now() + 3200;
    }
    requestRender();
  }

  function stepMap(delta) {
    const list = state.index.maps;
    const i = list.findIndex(function (m) {
      return m.id === state.currentId;
    });
    const next = list[(i + delta + list.length) % list.length];
    showMap(next.id);
  }

  function updateHeader() {
    const entry = state.byId.get(state.currentId);
    document.getElementById('mapTitle').textContent = mapName(entry);
    const parts = [entry.file];
    const ref = refName(entry);
    if (ref) {
      parts.push(ref.label + ref.text);
    }
    parts.push(entry.interior ? t('interior') : t('exterior'));
    document.getElementById('mapSubtitle').textContent = parts.join(' ｜ ');
    const map = state.map;
    document.getElementById('sizeInfo').textContent = Math.round(map.w / CELL) + ' × ' + Math.round(map.h / CELL) + t('sizeCells');
  }

  function updateHash() {
    const hash = '#' + encodeURIComponent(state.currentId);
    if (location.hash !== hash) {
      history.replaceState(null, '', hash);
    }
  }

  function makeChip(text, title, className, onClick) {
    const chip = document.createElement('span');
    chip.className = 'chip' + (className ? ' ' + className : '');
    chip.textContent = text;
    chip.title = title || text;
    if (onClick) {
      chip.addEventListener('click', onClick);
    }
    return chip;
  }

  function updateLinks() {
    const out = document.getElementById('linksOut');
    const into = document.getElementById('linksIn');
    out.textContent = '';
    into.textContent = '';
    const seen = new Map();
    let unknown = 0;
    for (const t of state.map.teleports) {
      if (!t.to) {
        unknown++;
        continue;
      }
      if (!seen.has(t.to)) {
        seen.set(t.to, []);
      }
      seen.get(t.to).push(t);
    }
    if (!state.map.teleports.length) {
      out.appendChild(makeChip(t('noTeleports'), '', 'none'));
    }
    for (const [target, teleports] of seen) {
      const entry = state.byId.get(target);
      const walkOnly = teleports.every(function (t) {
        return t.s === 2;
      });
      const storyOnly = teleports.every(function (t) {
        return t.s === 1;
      });
      const prefix = walkOnly ? '🚶 ' : storyOnly ? '⟡ ' : '';
      const suffix = walkOnly ? t('walkSuffix') : storyOnly ? t('storySuffix') : '';
      const chip = makeChip(prefix + (entry ? mapName(entry) : target), (entry ? entry.zh + '\n' : '') + t('clickGo') + suffix, '', function () {
        showMap(target, { tx: teleports[0].tx, ty: teleports[0].ty });
      });
      out.appendChild(chip);
    }
    if (unknown) {
      out.appendChild(makeChip(t('unknownTargets') + unknown, t('unknownDesc'), 'unknown'));
    }
    const sources = new Set();
    for (const link of state.index.links) {
      if (link[1] === state.currentId) {
        sources.add(link[0]);
      }
    }
    if (!sources.size) {
      into.appendChild(makeChip(t('noSource'), '', 'none'));
    }
    for (const source of sources) {
      const entry = state.byId.get(source);
      into.appendChild(makeChip(entry ? mapName(entry) : source, (entry ? entry.zh + '\n' : '') + t('clickBack'), '', function () {
        showMap(source, { highlightTo: state.currentId });
      }));
    }
  }

  // ---------- 侧栏 ----------

  function matchesEntry(entry, query) {
    return (entry.id + ' ' + entry.file + ' ' + (entry.zh || '') + ' ' + (entry.zhMap || '') + ' ' + (entry.de || '') + ' ' + (entry.en || '') + ' ' + (entry.enMap || '')).toLowerCase().includes(query);
  }

  function buildSidebar() {
    const nav = document.getElementById('mapList');
    nav.textContent = '';
    const query = state.filter.trim().toLowerCase();
    const frag = document.createDocumentFragment();
    for (const region of state.index.regions) {
      const maps = region.maps.map(function (id) {
        return state.byId.get(id);
      });
      const shown = query ? maps.filter(function (m) {
        return matchesEntry(m, query);
      }) : maps;
      if (!shown.length) {
        continue;
      }
      const details = document.createElement('details');
      details.className = 'region';
      details.dataset.region = region.id;
      // 嵌在别的地区目录下的子地区：缩进显示，名字去掉编号前缀
      const depth = region.id.split('/').length - 1;
      if (depth > 0) {
        details.classList.add('regionSub');
      }
      const isOpen = query ? true : Boolean(state.currentId && region.maps.includes(state.currentId));
      details.open = isOpen;
      const summary = document.createElement('summary');
      const shortName = region.id.split('/').pop();
      // 顶级地区保留游戏里的地区编号（也是章节顺序），子地区去掉自己的编号
      const displayName = depth > 0 ? shortName.replace(/^\d+-/, '') : shortName;
      const regionLabel = regionName(region);
      const countText = lang === 'zh' ? '（' + shown.length + '）' : ' (' + shown.length + ')';
      summary.textContent = (depth > 0 ? '└ ' : '') + displayName + (regionLabel ? ' · ' + regionLabel : '') + countText;
      summary.title = region.id;
      details.appendChild(summary);
      const ul = document.createElement('ul');
      for (const m of shown) {
        const li = document.createElement('li');
        li.dataset.id = m.id;
        const ref = refName(m);
        li.title = m.file + (ref ? '\n' + ref.label + ref.text : '');
        li.textContent = mapName(m);
        li.addEventListener('click', function () {
          showMap(m.id);
        });
        ul.appendChild(li);
      }
      details.appendChild(ul);
      frag.appendChild(details);
    }
    nav.appendChild(frag);
    updateSidebarActive();
  }

  function updateSidebarActive() {
    const nav = document.getElementById('mapList');
    const active = nav.querySelector('li.active');
    if (active) {
      active.classList.remove('active');
    }
    for (const li of nav.querySelectorAll('li')) {
      if (li.dataset.id === state.currentId) {
        li.classList.add('active');
        const details = li.closest('details');
        if (details) {
          details.open = true;
        }
        if (!state.filter) {
          li.scrollIntoView({ block: 'nearest' });
        }
        break;
      }
    }
  }

  // ---------- 交互 ----------

  function hitMarker(sx, sy) {
    // 命中最接近的传送点或兴趣点
    let best = null;
    let bestDist = 13;
    for (const t of visibleTeleports()) {
      const p = toScreen(t.x, t.y);
      const d = Math.hypot(p[0] - sx, p[1] - sy);
      if (d < bestDist) {
        best = t;
        bestDist = d;
      }
    }
    for (const poi of visiblePois()) {
      const p = toScreen(poi.x, poi.y);
      const d = Math.hypot(p[0] - sx, p[1] - markerLift() - sy);
      if (d < bestDist) {
        best = poi;
        bestDist = d;
      }
    }
    return best;
  }

  function localPoint(e) {
    const rect = canvas.getBoundingClientRect();
    return [e.clientX - rect.left, e.clientY - rect.top];
  }

  function bindCanvasEvents() {
    canvas.addEventListener('wheel', function (e) {
      e.preventDefault();
      const p = localPoint(e);
      const factor = e.deltaY < 0 ? 1.18 : 1 / 1.18;
      zoomAt(p[0], p[1], factor);
    }, { passive: false });

    canvas.addEventListener('pointerdown', function (e) {
      const p = localPoint(e);
      state.drag = { sx: p[0], sy: p[1], vx: state.view.x, vy: state.view.y, moved: false, button: e.button };
      try {
        canvas.setPointerCapture(e.pointerId);
      } catch (err) {
        // 合成事件没有可捕获的指针，忽略
      }
    });

    canvas.addEventListener('pointermove', function (e) {
      const p = localPoint(e);
      const drag = state.drag;
      if (drag) {
        const dx = p[0] - drag.sx;
        const dy = p[1] - drag.sy;
        if (!drag.moved && Math.hypot(dx, dy) > 3) {
          drag.moved = true;
          canvas.classList.add('dragging');
        }
        if (drag.moved) {
          const scale = state.view.scale;
          state.view.x = drag.vx - dx / scale;
          state.view.y = drag.vy - dy / scale;
          requestRender();
        }
        return;
      }
      const hit = hitMarker(p[0], p[1]);
      canvas.classList.toggle('pointing', Boolean(hit));
      if (hit !== state.hover) {
        state.hover = hit;
        requestRender();
      }
      updateTooltip(hit, p[0], p[1]);
      updatePosInfo(p[0], p[1]);
    });

    canvas.addEventListener('pointerleave', function () {
      tooltip.hidden = true;
      if (state.hover) {
        state.hover = null;
        requestRender();
      }
      document.getElementById('posInfo').textContent = '—';
    });

    canvas.addEventListener('pointerup', function (e) {
      const drag = state.drag;
      state.drag = null;
      canvas.classList.remove('dragging');
      if (!drag) {
        return;
      }
      if (drag.moved) {
        rememberView();
        return;
      }
      if (drag.button !== 0) {
        return;
      }
      const p = localPoint(e);
      const hit = hitMarker(p[0], p[1]);
      if (!hit || !hit.to) {
        return;
      }
      // 地图内传送（如无尽深渊·第2段的洞穴）：不重载地图，直接把视野移到落点。
      // 走 showMap 的话 rememberView 总会先存下当前视口，落点居中会被"恢复视口"抢掉，看起来就像点了没反应
      if (hit.to === state.currentId && typeof hit.tx === 'number') {
        const map = state.map;
        const px = (hit.tx - map.x0) * CELL;
        const py = (map.y1 - hit.ty) * CELL;
        centerOn(px, py, Math.min(8, Math.max(state.view.scale, 0.8)));
        state.landing = { x: px, y: py, until: performance.now() + 2600 };
        requestRender();
        return;
      }
      showMap(hit.to, { tx: hit.tx, ty: hit.ty });
    });
  }

  function updatePosInfo(sx, sy) {
    const map = state.map;
    if (!map) {
      return;
    }
    const px = state.view.x + sx / state.view.scale;
    const py = state.view.y + sy / state.view.scale;
    if (px < 0 || py < 0 || px > map.w || py > map.h) {
      document.getElementById('posInfo').textContent = '—';
      return;
    }
    const worldX = map.x0 + px / CELL;
    const worldY = map.y1 - py / CELL;
    document.getElementById('posInfo').textContent = t('cellShort') + ' (' + Math.floor(worldX) + ', ' + Math.floor(worldY) + ')　' + t('worldCoord') + ' (' + worldX.toFixed(1) + ', ' + worldY.toFixed(1) + ')';
  }

  function updateTooltip(hit, sx, sy) {
    if (!hit) {
      tooltip.hidden = true;
      return;
    }
    const isEnemy = hit.k === 'enemy';
    const title = isEnemy ? (hit.d ? hit.d : t('enemy')) : tr(hit.n);
    let html = '<b>' + escapeHtml(title) + '</b><br>';
    if (hit.k) {
      // 兴趣点
      if (hit.k === 'npc' || hit.k === 'npcPassive') {
        // 有中文名时说明里存的是对象原名，一并显示便于对照
        html += (hit.k === 'npcPassive' ? t('passiveNpc') : t('npc')) + (hit.d ? '<br><span style="color:#8f9aab">' + t('originalName') + escapeHtml(hit.d) + '</span>' : '');
      } else if (isEnemy) {
        html += (hit.d.includes('Boss') ? '<span style="color:#ff9a9a">Boss</span>　' : t('enemy') + '　') + escapeHtml(tr(hit.n));
      } else if (hit.k === 'chest') {
        html += t('chest') + '<br>' + (hit.d ? t('contents') + escapeHtml(tr(hit.d)) : t('contentsEmpty'));
      } else {
        html = '<b>' + escapeHtml(tr(hit.n)) + '</b>';
      }
    } else {
      const target = hit.to ? state.byId.get(hit.to) : null;
      html += hit.s === 1 ? t('storyTeleport') : hit.s === 2 ? t('walkLink') : t('teleport');
      html += target ? ' → ' + escapeHtml(mapName(target)) : ' → <span style="color:#ff9a9a">' + escapeHtml(t('unknownMap')) + '</span>';
      html += '<br>' + t('landing') + ' (' + hit.tx + ', ' + hit.ty + ')';
      if (target) {
        html += '<br><span style="color:#8f9aab">' + t('clickGo') + '</span>';
      }
    }
    tooltip.innerHTML = html;
    tooltip.hidden = false;
    const rect = wrap.getBoundingClientRect();
    let left = sx + 16;
    let top = sy + 16;
    if (left + tooltip.offsetWidth > rect.width - 8) {
      left = sx - tooltip.offsetWidth - 12;
    }
    if (top + tooltip.offsetHeight > rect.height - 8) {
      top = sy - tooltip.offsetHeight - 12;
    }
    tooltip.style.left = left + 'px';
    tooltip.style.top = top + 'px';
  }

  function escapeHtml(text) {
    return String(text).replace(/[&<>"]/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
    });
  }

  function bindUiEvents() {
    const langSelect = document.getElementById('langSelect');
    if (langSelect) {
      langSelect.value = lang;
      langSelect.addEventListener('change', function () {
        setLang(langSelect.value);
      });
    }
    const search = document.getElementById('searchInput');
    search.addEventListener('input', function () {
      state.filter = search.value;
      buildSidebar();
    });
    search.addEventListener('keydown', function (e) {
      if (e.key !== 'Enter') {
        return;
      }
      const query = state.filter.trim().toLowerCase();
      const first = state.index.maps.find(function (m) {
        return matchesEntry(m, query);
      });
      if (first) {
        showMap(first.id);
      }
    });
    document.getElementById('prevBtn').addEventListener('click', function () {
      stepMap(-1);
    });
    document.getElementById('nextBtn').addEventListener('click', function () {
      stepMap(1);
    });
    document.getElementById('fitBtn').addEventListener('click', function () {
      if (state.map) {
        fitView();
        requestRender();
      }
    });
    document.getElementById('fullBtn').addEventListener('click', showActualSize);
    const sidebar = document.getElementById('sidebar');
    const toggleSidebar = function () {
      setSidebarHidden(!sidebar.classList.contains('collapsed'));
    };
    document.getElementById('sidebarBtn').addEventListener('click', toggleSidebar);
    document.getElementById('sidebarHandle').addEventListener('click', toggleSidebar);
    const panel = document.getElementById('layerPanel');
    document.querySelector('#layerPanel .layerTitle').addEventListener('click', function () {
      panel.classList.toggle('collapsed');
    });
    for (const input of panel.querySelectorAll('input[data-layer]')) {
      input.checked = Boolean(state.layers[input.dataset.layer]);
      input.addEventListener('change', function () {
        state.layers[input.dataset.layer] = input.checked;
        saveLayers();
        requestRender();
      });
    }
    window.addEventListener('keydown', function (e) {
      if (e.target.tagName === 'INPUT') {
        return;
      }
      if (e.key === 'ArrowLeft') {
        stepMap(-1);
      } else if (e.key === 'ArrowRight') {
        stepMap(1);
      } else if (e.key === '+' || e.key === '=') {
        zoomAt(wrap.clientWidth / 2, wrap.clientHeight / 2, 1.25);
      } else if (e.key === '-' || e.key === '_') {
        zoomAt(wrap.clientWidth / 2, wrap.clientHeight / 2, 0.8);
      } else if (e.key === 'f' || e.key === 'F') {
        if (state.map) {
          fitView();
          requestRender();
        }
      } else if (e.key === '1') {
        showActualSize();
      } else if (e.key === 'g' || e.key === 'G') {
        const input = panel.querySelector('input[data-layer="grid"]');
        input.checked = !input.checked;
        input.dispatchEvent(new Event('change'));
      }
    });
    window.addEventListener('hashchange', function () {
      const id = decodeURIComponent(location.hash.slice(1));
      if (id && id !== state.currentId) {
        showMap(id);
      }
    });
    new ResizeObserver(function () {
      resizeCanvas();
    }).observe(wrap);
    window.addEventListener('beforeunload', function () {
      if (persistTimer !== null) {
        clearTimeout(persistTimer);
        persistTimer = null;
      }
      try {
        localStorage.setItem(VIEW_STORAGE_KEY, JSON.stringify(state.views));
      } catch (e) {
        // 忽略存储失败
      }
    });
  }

  async function boot() {
    bindUiEvents();
    bindCanvasEvents();
    let sidebarHidden = false;
    try {
      sidebarHidden = localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1';
    } catch (e) {
      // 读取失败就按展开处理
    }
    setSidebarHidden(sidebarHidden);
    resizeCanvas();
    try {
      await loadScript('data/loc.js');
    } catch (e) {
      // 旧版数据没有 loc.js：名称保持中文原样
    }
    try {
      await loadScript('data/index.js');
      await loadScript('data/atlas.js');
      state.sheets = await Promise.all(state.atlas.sheets.map(function (sheet) {
        return loadImage('data/' + sheet);
      }));
    } catch (err) {
      loadingEl.hidden = false;
      loadingEl.textContent = String(err.message || err);
      document.getElementById('mapTitle').textContent = t('loadingFail');
      return;
    }
    buildSidebar();
    const fromHash = decodeURIComponent(location.hash.slice(1));
    const first = state.byId.has(fromHash) ? fromHash : (state.index.maps[0] && state.index.maps[0].id);
    if (first) {
      showMap(first);
    } else {
      document.getElementById('mapTitle').textContent = t('noMaps');
    }
  }

  // 对外接口：控制台或书签脚本里可以用 EDAtlas.showMap('地区/地图', x, y) 直接打开某张地图
  window.EDAtlas = {
    showMap: function (id, tx, ty) {
      return showMap(id, typeof tx === 'number' ? { tx: tx, ty: ty } : undefined);
    },
    getCurrentId: function () {
      return state.currentId;
    },
    // 当前地图上可见传送点 / 兴趣点的屏幕坐标，便于调试和自动化
    getTeleports: function () {
      return state.map ? visibleTeleports().map(function (t) {
        const p = toScreen(t.x, t.y);
        return { x: Math.round(p[0]), y: Math.round(p[1]), to: t.to, name: t.n };
      }) : [];
    },
    getPois: function () {
      return state.map ? visiblePois().map(function (poi) {
        const p = toScreen(poi.x, poi.y);
        return {
          x: Math.round(p[0]), y: Math.round(p[1] - markerLift()), k: poi.k, n: poi.n, d: poi.d,
          wx: state.map.x0 + poi.x / CELL, wy: state.map.y1 - poi.y / CELL
        };
      }) : [];
    },
    // 把视图居中到某个游戏坐标（地图数据右下角显示的那种坐标）
    centerAt: function (wx, wy, scale) {
      const map = state.map;
      if (!map) {
        return;
      }
      const px = (wx - map.x0) * CELL;
      const py = (map.y1 - wy) * CELL;
      centerOn(px, py, scale || Math.max(state.view.scale, 1.5));
      state.landing = { x: px, y: py, until: performance.now() + 2000 };
      requestRender();
    }
  };

  boot();
})();
