import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";

import { districtOf, inBatches, invalidateHomesCache, readDistricts, readHomes } from "./staticData";
import { DISTRICT_ZOOM, boundsCenter, boundsOf, districtAt, groupComplexes, insideBounds, loadScope,
  hasValidCoordinates, positionedComplexes, stabilizeList } from "./mapData";
import { SEOUL_ALL, unionBounds } from "./regionBounds.mjs";
import { highlightPins } from "./mapHighlights.mjs";
import { JEONSE_GRADES, jeonseScope, loadJeonse, jeonseMatches, withJeonse,
  jeonseMonth, untilNextJeonseMonth } from "./jeonseMap.mjs";
import Account, { NoteEditor, useAccount } from "./Account";
import DistrictMap from "./DistrictMap";
import ComplexList, { DistrictSummary, sortComplexes } from "./ComplexList";
import { isPublicMonth, publicComparisonProfile } from "./publicForecast.mjs";
import Personal from "./Personal";
import ComplexDetail, { useForecast } from "./ComplexDetail";
import Comparison from "./Comparison";
import Performance from "./Performance";
import SearchBar from "./SearchBar";
import { Brand, Entry, AccountActions, CompareTray, preferenceFilters } from "./Experience";
import FilterPanel, { AppliedFilters, FilterBar } from "./FilterPanel";
import MapLayers, { DongSwitch } from "./MapLayers";
import { inDong, nearestDong } from "./dongScope.mjs";
import { facilityPlaces } from "./nearbyPlaces.mjs";
import SideRail, { railCurrent } from "./SideRail";
import { buildSearch, parseUrlState } from "./urlState.mjs";
import { comparisonRequest, supportsComparisonLists } from "./accountCompatibility.mjs";

import { EMPTY_FILTERS, activeFilters, matchingComplex } from "./housingAnalysis.mjs";
import { TRADE_LABEL, dongOf, formatEok, groupPyeongLabel, markerGroup } from "./display.mjs";
import { readReportOnce } from "./performance.mjs";
import HoverHint from "./HoverHint";

const entry = new URLSearchParams(window.location.search);
const initialUrl = parseUrlState(window.location.search);
const initialGu = initialUrl.gu && initialUrl.gu !== SEOUL_ALL ? initialUrl.gu : "";
// 지도 상태가 담긴 주소(공유 링크, 새로고침)는 바로 지도를 열고, 그 밖의 주소는 시작 화면을 연다.
const isEntryUrl = search => {
  const query = new URLSearchParams(search);
  return query.get("map") !== "1" && !["gu", "complex_id", "mode", "horizon"].some(key => query.has(key));
};
const MAX_COMPARED = 4;
const LIST_STEP = 100;
const REFRESH_MS = 5 * 60 * 1000;
// A picked region keeps its name while the map center stays this close (degrees) to where it was sent.
const REGION_HOLD = 0.003;
const PANEL_TITLES = {list: "단지 목록", detail: "단지 상세", account: "내 집핏", filter: "조건으로 찾기"};
const NARROW_MEDIA = "(max-width: 959px)";
const ROOMY_MEDIA = "(min-width: 1280px)";
const isRoomyNow = () => typeof window !== "undefined" && typeof window.matchMedia === "function" &&
  window.matchMedia(ROOMY_MEDIA).matches;
const isNarrowNow = () => typeof window !== "undefined" && typeof window.matchMedia === "function" &&
  window.matchMedia(NARROW_MEDIA).matches;

// Rows of every district requested so far; staticData.js keeps the five-minute cache.
function useDistrictStore() {
  const [rows, setRows] = useState({});
  const grouped = useRef(new WeakMap());
  const load = useCallback(async name => {
    const next = await readHomes([name]);
    setRows(previous => previous[name]?.length === next.length && previous[name][0] === next[0]
      ? previous : {...previous, [name]: next});
    return next;
  }, []);
  const complexesOf = useCallback(name => {
    const list = rows[name];
    if (!list) return null;
    if (!grouped.current.has(list)) grouped.current.set(list, groupComplexes(list));
    return grouped.current.get(list);
  }, [rows]);
  return {rows, load, complexesOf};
}

function useJeonseMap(listed, enabled, grades, refresh, loading) {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState(null);
  const [progress, setProgress] = useState(null);
  const generation = useRef(0);
  const scope = useMemo(() => enabled && !loading ? jeonseScope(listed) : "", [enabled, listed, loading]);
  const month = enabled ? jeonseMonth() : "";
  const query = useMemo(() => ({scope, month}), [scope, month, attempt, refresh]);
  const current = result?.query === query ? result : null;
  const wanted = Boolean(scope && grades.length);
  useEffect(() => {
    if (!enabled) return;
    let timer, hiddenAt = document.hidden ? Date.now() : null;
    const schedule = () => {
      const now = Date.now();
      if (jeonseMonth(now) !== month) setAttempt(n => n + 1);
      // A full month may exceed the browser's signed 32-bit timeout limit.
      else timer = setTimeout(schedule, Math.min(untilNextJeonseMonth(now), 2147483647));
    };
    const onVisibility = () => {
      if (document.hidden) hiddenAt = Date.now();
      else {
        if (jeonseMonth() !== month || (hiddenAt !== null && Date.now() - hiddenAt >= REFRESH_MS)) {
          setAttempt(n => n + 1);
        }
        hiddenAt = null;
      }
    };
    schedule();
    document.addEventListener("visibilitychange", onVisibility);
    return () => { clearTimeout(timer); document.removeEventListener("visibilitychange", onVisibility); };
  }, [enabled, month]);
  useEffect(() => {
    const turn = ++generation.current;
    setProgress(null);
    setResult(previous => previous?.query === query ? previous : null);
    if (!wanted || current) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      const active = () => turn === generation.current && !controller.signal.aborted && query.month === jeonseMonth();
      try {
        const data = await loadJeonse(query.scope, controller.signal, fetch, value => {
          if (active()) setProgress({query, value});
        });
        if (active()) setResult({query, data});
      } catch {
        if (active()) setResult({query, error: "전세 거래 예측을 불러오지 못했습니다."});
      }
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, wanted, current]);
  const matches = useMemo(() => enabled ? jeonseMatches(listed, current?.data, grades) : null,
    [enabled, listed, current, grades]);
  return {matches, jeonseLoading: wanted && !current, jeonseError: wanted && current?.error || "",
    jeonseProgress: wanted && !current && progress?.query === query ? progress.value : null,
    retryJeonse: () => setAttempt(n => n + 1)};
}

function App() {
  const [entryScreen, setEntryScreen] = useState(isEntryUrl(window.location.search));
  const [mode, setMode] = useState(initialUrl.mode);
  const [conditionScope, setConditionScope] = useState(null);
  const [districts, setDistricts] = useState([]);
  const [attempt, setAttempt] = useState(0);
  const [listError, setListError] = useState("");
  const {rows, load, complexesOf} = useDistrictStore();
  const [mapView, setMapView] = useState(null);
  const [filters, setFilters] = useState(initialUrl.filters);
  const [region, setRegion] = useState({district: initialGu || "광진구", dong: ""});
  // The only district that loads until the user moves the map (first view, picked district or dong).
  const [pinned, setPinned] = useState(initialGu || "광진구");
  const [selection, setSelection] = useState(null);
  // 동 고정: 누른 순간의 구·동 한 쌍. 주소에는 넣지 않는다.
  const [dongLock, setDongLock] = useState(null);
  const [narrow, setNarrow] = useState(isNarrowNow);
  const [roomy, setRoomy] = useState(isRoomyNow);
  // 왼쪽 메뉴: 960px 이상은 접힘(72px) ↔ 펼침(168px), 미만은 서랍. 펼침 여부는 저장하지 않는다.
  const [railOpen, setRailOpen] = useState(false);
  const [panel, setPanel] = useState(() => ({view: "list", open: !isNarrowNow()}));
  const [searchOpen, setSearchOpen] = useState(false);
  const [sort, setSort] = useState("count");
  const [horizon, setHorizon] = useState(initialUrl.horizon ?? 6);
  const [showBadges, setShowBadges] = useState(false);
  const [jeonseEnabled, setJeonseEnabled] = useState(false);
  const [jeonseGrades, setJeonseGrades] = useState(JEONSE_GRADES);
  const [jeonseRefresh, setJeonseRefresh] = useState(0);
  const [shown, setShown] = useState(LIST_STEP);
  const [hovered, setHovered] = useState(null);
  const [showFacilities, setShowFacilities] = useState(false);
  const [compared, setCompared] = useState([]);
  const [compareOpen, setCompareOpen] = useState(false);
  // H-2: 접힌 알약 `비교 N/4` ↔ 펼친 비교 바. 처음 한 개를 담을 때 한 번만 자동으로 펼친다.
  const [trayOpen, setTrayOpen] = useState(false);
  const trayAutoOpened = useRef(false);
  const [performanceOpen, setPerformanceOpen] = useState(false);
  const [report, setReport] = useState(null);
  const [noteOpen, setNoteOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const rawAccount = useAccount();
  const profile = useMemo(() => publicComparisonProfile(rawAccount.profile), [rawAccount.profile]);
  const account = {...rawAccount, profile};
  const pendingAccountAction = useRef(null);
  const previousUsername = useRef(null);
  useEffect(() => {
    if (previousUsername.current && !account.profile.username) pendingAccountAction.current = null;
    previousUsername.current = account.profile.username;
  }, [account.profile.username]);
  const map = useRef(null);
  const searchRef = useRef(null);
  const listPaneRef = useRef(null);
  const pendingPinReveal = useRef(null);
  const zoomAt = useRef(16);
  zoomAt.current = mapView?.zoom ?? 16;
  const request = useRef(0);
  const homeRevision = useRef(0);
  const revision = homeRevision.current;
  const mapViewRef = useRef(null);
  mapViewRef.current = mapView;
  const heldRegion = useRef(null);
  const heldView = useRef(null);
  const seoulView = useRef(false);
  const navState = useRef(null);
  navState.current = {entryScreen, compareOpen, performanceOpen, selection, view: panel.view};

  useEffect(() => {
    let active = true;
    readReportOnce().then(data => { if (active) setReport(data); }).catch(() => {});
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const query = window.matchMedia(NARROW_MEDIA);
    const onWidthChange = event => {
      setNarrow(event.matches);
      setRailOpen(false);
      setPanel(previous => ({...previous, open: !event.matches}));
    };
    const roomyQuery = window.matchMedia(ROOMY_MEDIA);
    const onRoomyChange = event => { setRoomy(event.matches); setRailOpen(false); };
    query.addEventListener?.("change", onWidthChange);
    roomyQuery.addEventListener?.("change", onRoomyChange);
    return () => {
      query.removeEventListener?.("change", onWidthChange);
      roomyQuery.removeEventListener?.("change", onRoomyChange);
    };
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const current = navState.current;
      // 시작 화면과 지도 사이의 이동은 주소로 가린다.
      if (isEntryUrl(window.location.search)) showEntry();
      else if (current.entryScreen) {
        setEntryScreen(false);
        setMode(parseUrlState(window.location.search).mode);
      }
      else if (current.compareOpen) setCompareOpen(false);
      else if (current.performanceOpen) setPerformanceOpen(false);
      else if (current.selection) {
        request.current += 1;
        setSelection(null);
        setPanel(p => p.view === "detail" ? {...p, view: "list", open: true} : p);
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const pushNav = useCallback(tag => {
    try { window.history.pushState({jipfit: tag}, ""); } catch { /* ignore history errors */ }
  }, []);
  const closeLayer = useCallback((tag, fallback) => {
    if (window.history.state?.jipfit === tag) window.history.back(); // popstate가 실제로 닫음
    else fallback();
  }, []);

  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 5000);
    return () => clearTimeout(timer);
  }, [notice]);

  useEffect(() => {
    let active = true;
    setListError("");
    readDistricts().then(list => { if (active) setDistricts(list); },
      err => { if (active) setListError(err.message); });
    return () => { active = false; };
  }, [attempt]);

  const onMapReady = useCallback(api => { map.current = api; }, []);
  const onViewport = useCallback(next => setMapView(previous =>
    previous && JSON.stringify(previous) === JSON.stringify(next) ? previous : next), []);

  // Turning the places on also brings all of them into view: the nearest hospital or store is often 1-2km away.
  function toggleFacilities(on) {
    setShowFacilities(on);
    if (!on || !selectedComplex) return;
    const places = facilityPlaces(selectedComplex.facilities, forecastState.data?.explanation);
    const box = boundsOf([selectedComplex, ...places.map(([, , , latitude, longitude]) => ({latitude, longitude}))]
      .filter(hasValidCoordinates));
    if (!places.length || !box) return;
    const lat = (box[2] - box[0]) * 0.12, lng = (box[3] - box[1]) * 0.12;
    map.current?.fitBounds([box[0] - lat, box[1] - lng, box[2] + lat, box[3] + lng], DISTRICT_ZOOM + 1, 17);
  }

  function fitSeoulConditions() {
    const bounds = unionBounds(districts);
    if (bounds) map.current?.fitBounds(bounds, DISTRICT_ZOOM);
  }

  // A Seoul-wide search can be submitted before the first district load.
  const fitted = useRef(false);
  useEffect(() => {
    if (fitted.current || !districts.length) return;
    fitted.current = true;
    if (conditionScope === "") return fitSeoulConditions();
    const startName = districts.some(d => d.name === initialGu) ? initialGu : "광진구";
    if (startName !== region.district) { setRegion({district: startName, dong: ""}); setPinned(startName); }
    const start = districts.find(d => d.name === startName);
    if (!start?.bounds) {
      setPinned(null);
      return;
    }
    heldRegion.current = boundsCenter(start.bounds);
    heldView.current = mapView;
    map.current?.fitBounds(start.bounds, DISTRICT_ZOOM + 1);
  }, [districts, conditionScope]);

  // The search bar names the district at the map center; moving the map (or zooming out to the district view)
  // drops the picked dong and lets the neighboring districts load.
  useEffect(() => {
    if (!mapView) return;
    const held = heldRegion.current;
    // The view the hold was set in is the one before the requested move, not a move by the user.
    if (held && mapView === heldView.current) return;
    const near = Boolean(held) && Math.abs(mapView.center[0] - held[0]) < REGION_HOLD &&
      Math.abs(mapView.center[1] - held[1]) < REGION_HOLD;
    // A picked district holds while zoomed in on its center; the all-Seoul view holds while zoomed out to its bounds.
    if (near && (seoulView.current ? mapView.zoom <= DISTRICT_ZOOM : mapView.zoom > DISTRICT_ZOOM)) return;
    heldRegion.current = null;
    seoulView.current = false;
    // Before the first fit the default map view must not release Gwangjin.
    if (fitted.current) setPinned(null);
    const district = districtAt(districts, ...mapView.center);
    if (district) setRegion(previous => previous.district === district && !previous.dong
      ? previous : {district, dong: ""});
  }, [mapView, districts]);

  function moveTo(district, dong, bounds, maxZoom) {
    heldRegion.current = boundsCenter(bounds);
    heldView.current = mapView;
    seoulView.current = false;
    setRegion({district, dong});
    setPinned(district);
    map.current?.fitBounds(bounds, DISTRICT_ZOOM + 1, maxZoom);
  }
  const pickDistrict = name => {
    setDongLock(null);
    if (name === SEOUL_ALL) {
      const bounds = unionBounds(districts);
      if (!bounds) return;
      setConditionScope(null);
      heldRegion.current = boundsCenter(bounds);
      heldView.current = mapView;
      seoulView.current = true;
      setRegion({district: SEOUL_ALL, dong: ""});
      setPinned(null);
      map.current?.fitBounds(bounds, 0, DISTRICT_ZOOM);
      return;
    }
    if (conditionScope !== null) setConditionScope(name);
    const bounds = districts.find(d => d.name === name)?.bounds;
    if (bounds) moveTo(name, "", bounds);
  };
  async function pickDong(district, dong) {
    setDongLock(null);
    setConditionScope(null);
    try {
      const complexes = positionedComplexes(groupComplexes(await load(district)))
        .filter(c => dongOf(c.complex_id) === dong);
      const bounds = boundsOf(complexes);
      if (bounds) moveTo(district, dong, bounds, 16);
    } catch (err) {
      setNotice(err.message);
    }
  }

  const zoomedOut = conditionScope === null && Boolean(mapView) && mapView.zoom <= DISTRICT_ZOOM;
  // A locked dong keeps its district's data however far the map moves.
  const scope = conditionScope !== null ? (conditionScope ? [conditionScope] : districts.map(d => d.name))
    : zoomedOut ? [] : dongLock ? [dongLock.district] : loadScope(districts, mapView?.bounds, pinned);
  const scopeKey = scope.join("|");
  const selectedDistrict = selection ? districtOf(selection.complexId) : "";
  // The district whose market summary sits above the list: the condition search's district, else the map's.
  const summaryName = conditionScope !== null ? conditionScope : zoomedOut ? "" : region.district;
  const summaryDistrict = summaryName ? districts.find(d => d.name === summaryName) : null;
  const wantedKey = [...new Set([...scope, selectedDistrict].filter(Boolean))].join("|");
  const [stale, setStale] = useState(false);

  useEffect(() => {
    const names = wantedKey ? wantedKey.split("|") : [];
    if (!names.length) return;
    let active = true;
    async function refresh(background) {
      try {
        if (background) invalidateHomesCache();
        await inBatches(names, load);
        if (active) {
          setListError("");
          setStale(false);
          if (background) setJeonseRefresh(n => n + 1);
        }
      } catch (err) {
        if (!active) return;
        if (background) setStale(true);
        else setListError(err.message);
      }
    }
    refresh(false);
    const timer = window.setInterval(() => refresh(true), REFRESH_MS);
    return () => { active = false; window.clearInterval(timer); };
  }, [wantedKey, attempt, load]);

  // Complexes of the districts in view, each with the passing area groups and the group its marker shows.
  const listLoading = !zoomedOut && (!scope.length || scope.some(name => !rows[name]));
  // Showing change badges only makes sense for groups that have a forecast, so the map and the list agree.
  const effectiveFilters = useMemo(
    () => showBadges ? {...filters, onlyReady: true} : filters, [filters, showBadges]);
  const positioned = useMemo(() => positionedComplexes(scope.flatMap(name => complexesOf(name) || [])),
    [scopeKey, complexesOf]);
  const mapped = useMemo(() => positioned.filter(complex => inDong(complex.complex_id, dongLock))
    .map(complex => matchingComplex(complex, effectiveFilters))
    .map(complex => complex && {...complex, marker: markerGroup(complex.groups)})
    .filter(complex => complex?.marker), [positioned, dongLock, effectiveFilters]);
  // The dong name uses the complexes before any condition filter, so a price chip never renames it.
  const centerDong = useMemo(() => region.dong ? {district: region.district, dong: region.dong}
    : nearestDong(positioned, mapView?.center), [positioned, mapView?.center, region]);
  const dongShown = dongLock || (conditionScope === null && !zoomedOut && !listLoading ? centerDong : null);
  useEffect(() => { if (dongLock && zoomedOut) setDongLock(null); }, [dongLock, zoomedOut]);
  const listOrder = useRef({key: "", ids: []});
  const listed = useMemo(() => {
    const inView = mapView && conditionScope === null && !dongLock ? mapped.filter(c => insideBounds(c, mapView.bounds)) : mapped;
    const key = JSON.stringify([sort, horizon, effectiveFilters]);
    const prevIds = listOrder.current.key === key ? listOrder.current.ids : [];
    const next = stabilizeList(inView, prevIds, list => sortComplexes(list, sort, horizon), listLoading);
    listOrder.current = {key, ids: next.map(c => c.complex_id)};
    return next;
  }, [mapped, mapView, conditionScope, dongLock, sort, horizon, effectiveFilters, listLoading]);
  const horizons = useMemo(() => [...new Set(mapped.flatMap(c => c.groups.flatMap(g =>
    Object.keys(g.returns || {}).map(Number).filter(isPublicMonth))))].sort((a, b) => a - b), [mapped]);
  useEffect(() => {
    if (horizons.length && !horizons.includes(horizon)) setHorizon(horizons.includes(6) ? 6 : horizons[0]);
  }, [horizons]);
  const {matches: visibleMatches, jeonseLoading, jeonseError, jeonseProgress, retryJeonse} = useJeonseMap(
    listed, jeonseEnabled, jeonseGrades, jeonseRefresh, listLoading);
  const visibleList = useMemo(() => withJeonse(listed, visibleMatches), [listed, visibleMatches]);
  const visibleMap = useMemo(() => withJeonse(mapped, visibleMatches), [mapped, visibleMatches]);
  useEffect(() => { setShown(LIST_STEP); }, [sort, horizon, effectiveFilters, jeonseEnabled, jeonseGrades]);
  useEffect(() => { if (!jeonseEnabled) setJeonseGrades(JEONSE_GRADES); }, [jeonseEnabled]);
  useEffect(() => {
    if (visibleMatches && !visibleMatches.has(hovered)) setHovered(null);
  }, [visibleMatches, hovered]);

  const selectedComplex = selection &&
    complexesOf(selectedDistrict)?.find(c => c.complex_id === selection.complexId);
  const home = selectedComplex ? selectedComplex.groups.find(g => g.area_group === selection.areaGroup) ||
    markerGroup(selectedComplex.groups) || selectedComplex.groups[0] : null;
  const sheetGroup = home?.marker_price_manwon ? home : markerGroup(selectedComplex?.groups) || home;
  const sheetSummary = selection && selectedComplex && sheetGroup
    ? `${selectedComplex.name} · ${TRADE_LABEL} ${formatEok(sheetGroup.marker_price_manwon)} · ${groupPyeongLabel(sheetGroup)}`
    : `${dongLock?.dong || "지도 범위"} ${visibleList.length.toLocaleString("ko-KR")}개 단지`;

  const forecastState = useForecast(home?.complex_id, home?.area_group);

  const select = useCallback((complexId, areaGroup, initialArea, deepLink = false) => {
    request.current += 1;
    if (!deepLink && !navState.current?.selection) pushNav("detail");
    setSelection({complexId, areaGroup, initialArea});
    setNoteOpen(false);
    setPanel(p => ({...p, view: "detail", open: true}));
  }, [pushNav]);
  const selectComplex = useCallback(c => {
    select(c.complex_id, c.jeonse?.area_group ?? c.marker.area_group, c.jeonse?.exclusive_m2);
    if (hasValidCoordinates(c)) {
      map.current?.focus(Number(c.latitude), Number(c.longitude), Math.max(zoomAt.current, 16));
    }
  }, [select]);
  // A pin always reveals its own row in the (often hidden) list, raising `shown` first when needed.
  const selectFromPin = useCallback(c => {
    const index = visibleList.findIndex(item => item.complex_id === c.complex_id);
    pendingPinReveal.current = index >= 0 ? c.complex_id : null;
    if (index >= 0) setShown(previous => Math.max(previous, index + 1));
    selectComplex(c);
    if (narrow) setPanel(previous => ({...previous, view: "detail", open: false}));
  }, [visibleList, selectComplex, narrow]);
  useEffect(() => {
    const id = pendingPinReveal.current;
    if (!id) return;
    const pane = listPaneRef.current;
    const button = pane && [...pane.querySelectorAll(".complex-list .home[data-complex-id]")]
      .find(node => node.dataset.complexId === id);
    // A closed mobile sheet hides the list (no layout), so keep the request until the list is visible again.
    if (!button || !pane.clientHeight) return;
    pendingPinReveal.current = null;
    const paneRect = pane.getBoundingClientRect();
    const rowRect = (button.closest(".home-row") || button).getBoundingClientRect();
    const rowTop = pane.scrollTop + rowRect.top - paneRect.top;
    const centered = rowTop - Math.max(12, (pane.clientHeight - rowRect.height) / 2);
    pane.scrollTop = Math.max(0, Math.min(centered, pane.scrollHeight - pane.clientHeight));
  }, [selection, shown, visibleList, panel.view, panel.open]);
  const findComplex = useCallback(async id => {
    const complex = groupComplexes(await load(districtOf(id))).find(c => c.complex_id === id);
    if (!complex) throw new Error("저장한 단지 또는 면적군을 찾을 수 없습니다.");
    return complex;
  }, [load]);
  // Opens a complex that may be outside the loaded districts and moves the map to it.
  const goTo = useCallback(async (complexId, areaGroup, initialArea) => {
    const turn = ++request.current;
    try {
      const complex = await findComplex(complexId);
      if (turn !== request.current) return;
      setDongLock(lock => lock && inDong(complexId, lock) ? lock : null);
      const passing = matchingComplex(complex, filters);
      select(complexId, areaGroup ?? (markerGroup(passing?.groups) || markerGroup(complex.groups) ||
        complex.groups[0]).area_group, initialArea, Boolean(initialArea));
      // 단지를 연 구를 검색창에 유지한다(지도 중심이 옮겨 가도 그 단지 근처에서는 구 이름을 놓지 않는다).
      setRegion({district: districtOf(complexId), dong: ""});
      setPinned(districtOf(complexId));
      if (positionedComplexes([complex]).length) {
        heldRegion.current = [Number(complex.latitude), Number(complex.longitude)];
        heldView.current = mapViewRef.current;
        seoulView.current = false;
        map.current?.focus(complex.latitude, complex.longitude, 16);
      }
    } catch (err) {
      if (turn === request.current) setNotice(err.message);
    }
  }, [findComplex, filters, select]);

  const openedEntry = useRef(false);
  useEffect(() => {
    const id = entry.get("complex_id");
    const area = entry.get("exclusive_m2");
    const exact = /^\d{1,6}(?:\.\d{1,18})?$/.test(area) && Number(area) > 0;
    if (openedEntry.current || !id || !districts.some(d => d.name === districtOf(id)) || (!exact && !initialUrl.areaGroup)) return;
    openedEntry.current = true;
    setRegion({district:districtOf(id), dong:""});
    setPinned(districtOf(id));
    if (!exact) return goTo(id, initialUrl.areaGroup);
    // Match the sale model's nearest 5㎡ group, keeping the original decimal string for rentals.
    const units = Number(area) / 5;
    const nearest = units % 1 === .5 ? 2 * Math.round(units / 2) : Math.round(units);
    goTo(id, nearest * 5, area);
  }, [goTo, districts]);

  const closeDetail = () => closeLayer("detail", () => {
    request.current += 1;
    setSelection(null);
    setPanel(p => ({...p, view: "list", open: true}));
  });
  const closeCompare = useCallback(() => closeLayer("compare", () => setCompareOpen(false)), [closeLayer]);
  const closePerformance = useCallback(() => closeLayer("performance", () => setPerformanceOpen(false)), [closeLayer]);
  const showView = view => setPanel(p => ({...p, view, open: true}));
  const backFromAccount = () => showView(selection ? "detail" : "list");
  const logout = async () => {
    if (await account.submit("/logout", {})) account.setOnboarding(false);
  };
  const accountOpen = panel.view === "account" && panel.open;
  // Keep the renewal form mounted while the account panel is in front.
  const renewalVisible = mode === "renewal" && !accountOpen;
  const toggleAccount = () => {
    if (narrow) setSearchOpen(false);
    if (accountOpen) backFromAccount();
    else showView("account");
  };
  const openCompare = useCallback(() => {
    if (navState.current.entryScreen) return;
    pushNav("compare");
    setCompareOpen(true);
  }, [pushNav]);
  const openPerformance = useCallback(() => {
    pushNav("performance");
    setPerformanceOpen(true);
  }, [pushNav]);
  const openFilters = useCallback(() => {
    setPanel(previous => ({...previous, view: "filter", open: true}));
  }, []);
  const closeFilters = useCallback(() => {
    setPanel(previous => ({...previous, view: "list", open: true}));
  }, []);
  const closeRail = useCallback(() => setRailOpen(false), []);
  // 메뉴 항목. 겹쳐 뜨는 메뉴(960~1279px, 서랍)는 항목을 고르면 접힌다.
  const railSelect = key => {
    if (narrow || !roomy) setRailOpen(false);
    if (key === "performance") { if (!performanceOpen) openPerformance(); return; }
    setMode(key === "renewal" ? "renewal" : "sale");
    if (key === "renewal") {
      if (panel.view === "account" || panel.view === "filter") backFromAccount();
      if (narrow) setSearchOpen(false);
    } else if (key === "filters") openFilters();
    else if (key === "home") {
      if (selection) closeDetail();
      else showView("list");
    }
  };
  const showMapForRegion = () => {
    if (mode !== "renewal") return;
    setMode("sale");
    setPanel({view: "list", open: !narrow});
  };
  const focusSearch = useCallback(() => {
    setSearchOpen(true);
    requestAnimationFrame(() => searchRef.current?.focusSearch());
  }, []);
  const openDistrictPicker = useCallback(() => {
    setSearchOpen(true);
    requestAnimationFrame(() => searchRef.current?.openRegion());
  }, []);
  const resetConditions = useCallback(() => {
    setDongLock(null);
    setFilters(EMPTY_FILTERS);
    setConditionScope(null);
    setShowBadges(false);
    setJeonseEnabled(false);
  }, []);

  const saved = home && compared.find(item => item.complex_id === home.complex_id);
  const favorite = Boolean(account.profile.username && home &&
    account.profile.favorites.some(f => f.complex_id === home.complex_id && f.area_group === home.area_group));
  const currentNote = home ? (account.profile.notes || []).find(n => n.complex_id === home.complex_id)?.note || "" : "";
  const requireLogin = action => {
    pendingAccountAction.current = action || null;
    account.setNotice("로그인 후 저장을 이어갈 수 있어요. 고른 후보는 그대로 유지됩니다.");
    setNotice("탐색과 비교는 비회원도 이용할 수 있어요. 저장하려면 로그인해 주세요.");
    showView("account");
  };
  useEffect(() => {
    const action = pendingAccountAction.current;
    if (!account.profile.username || account.busy || account.onboarding || !action) return;
    pendingAccountAction.current = null;
    if (action.compare) {
      const compatible = comparisonRequest(action.body.items, action.body.months, action.body.name, account.profile);
      if (!compatible) {setNotice("현재는 두 단지 조합을 저장할 수 있어요. 4개 후보 비교는 계속 이용할 수 있어요."); openCompare(); return;}
      Object.assign(action, compatible);
    }
    account.submit(action.path, action.body).then(ok => {
      if (ok && revision === homeRevision.current) {
        setNotice("선택한 항목을 저장했어요."); if (action.compare) openCompare();
      }
    });
  }, [account.profile.username, account.busy, account.onboarding]);
  const favoriteOf = row => Boolean(account.profile.favorites.some(f => f.complex_id === row.complex_id && f.area_group === row.area_group));
  const toggleFavorite = (row = home) => {
    if (!row) return;
    const action = {path: "/favorite", body: {complex_id: row.complex_id, area_group: row.area_group, save: !favoriteOf(row)}};
    if (!account.profile.username) return requireLogin(action);
    account.submit(action.path, action.body).then(ok => {if (ok) setNotice(action.body.save ? "관심 단지에 저장했어요." : "관심 단지에서 해제했어요.");});
  };
  const toggleNote = () => {
    if (!account.profile.username) return requireLogin();
    setNoteOpen(open => !open);
  };
  const removeCompared = item => {
    setCompared(previous => previous.filter(c => c.complex_id !== item.complex_id));
    setNotice(item.name + "을 비교에서 뺐습니다.");
  };
  function toggleCompared(row) {
    if (revision !== homeRevision.current || navState.current.entryScreen) return;
    const existing = compared.find(c => c.complex_id === row.complex_id);
    if (existing?.area_group === row.area_group) return removeCompared(row);
    if (existing) setCompared(previous => previous.map(c => c.complex_id === row.complex_id ? row : c));
    else if (compared.length < MAX_COMPARED) setCompared(previous => [...previous, row]);
    else return setNotice("최대 네 단지를 비교합니다. 비교 창에서 한 단지를 빼 주세요.");
    setNotice(row.name + " " + groupPyeongLabel(row) + "을 비교에 담았습니다.");
  }

  useEffect(() => {
    if (compared.length < 1 || trayAutoOpened.current) return;
    trayAutoOpened.current = true;
    setTrayOpen(true);
  }, [compared.length]);

  const allRows = useMemo(() => Object.values(rows).flat(), [rows]);
  const highlights = useMemo(() => withJeonse(highlightPins(allRows, account.profile.favorites, compared), visibleMatches)
    .filter(pin => inDong(pin.complex_id, dongLock) || pin.complex_id === selection?.complexId),
  [allRows, account.profile.favorites, compared, visibleMatches, dongLock, selection?.complexId]);
  const districtCounts = useMemo(() => Object.fromEntries(
    Object.keys(rows).map(name => [name, positionedComplexes(complexesOf(name) || []).length])
  ), [rows, complexesOf]);
  const resolveHome = useCallback(async (id, area) => {
    const item = (await load(districtOf(id))).find(g => g.complex_id === id && (area == null || g.area_group === area));
    if (!item) throw new Error("저장한 단지 또는 면적군을 찾을 수 없습니다.");
    return item;
  }, [load]);
  const selectSaved = useCallback(item => {
    if (revision !== homeRevision.current || navState.current.entryScreen) return;
    setMode("sale");
    goTo(item.complex_id, item.area_group);
  }, [goTo, revision]);
  const openSavedComparison = useCallback((items, months) => {
    if (revision !== homeRevision.current || navState.current.entryScreen || !isPublicMonth(months)) return;
    setCompared(items);
    setHorizon(months);
    openCompare();
  }, [openCompare, revision]);

  // 고른 구·기간·단지·모드·핵심 필터를 주소에 반영해 새로고침과 링크 공유에서 같은 화면으로 돌아오게 한다.
  // history.state는 그대로 둔다(뒤로 가기 처리가 이 값을 읽는다). 시작 화면이 떠 있는 동안은 주소를 바꾸지 않는다.
  useEffect(() => {
    if (entryScreen) return;
    const search = buildSearch(window.location.search, {
      // 단지를 열었으면 그 단지의 구를 쓴다(지도 중심이 따라오기 전의 일시적인 구 이름을 주소에 남기지 않는다).
      gu: selection ? districtOf(selection.complexId) : region.district === SEOUL_ALL ? "" : region.district, horizon, complexId: selection?.complexId || "",
      areaGroup: selection?.areaGroup ?? null, exclusiveM2: selection?.initialArea || "", mode, filters});
    if (search !== window.location.search) {
      try { window.history.replaceState(window.history.state, "", window.location.pathname + search); } catch { /* ignore */ }
    }
  }, [entryScreen, region.district, horizon, selection, mode, filters]);

  const paneClass = view => "panel-view" + (panel.view === view ? "" : " inactive");
  function applyConditionScope(next) {
    setDongLock(null);
    if (next === null) { setConditionScope(null); return; }
    if (next === "") { setConditionScope(""); fitSeoulConditions(); return; }
    setConditionScope(next);
    pickDistrict(next);
  }
  function showEntry() {
    homeRevision.current += 1;
    request.current += 1;
    openedEntry.current = true;
    pendingAccountAction.current = null;
    setEntryScreen(true);
    setDongLock(null);
    setMode("sale");
    setJeonseEnabled(false);
    setSearchOpen(false);
    setPerformanceOpen(false);
    setCompareOpen(false);
    setNoteOpen(false);
    setShowFacilities(false);
    setSelection(null);
    setPanel({view: "list", open: !narrow});
    setHovered(null);
    setNotice("");
  }
  function returnToEntry() {
    showEntry();
    // 상세·비교·성능 창의 기록은 바꿔 쓰고, 지도 위에는 새로 쌓아 뒤로 가기로 지도에 돌아갈 수 있게 한다.
    const layered = ["detail", "compare", "performance"].includes(window.history.state?.jipfit);
    window.history[layered ? "replaceState" : "pushState"]({jipfit: "entry"}, "", "/");
  }
  // 지도를 새 기록으로 쌓아 뒤로 가기가 시작 화면으로 이어지게 한다. 주소는 곧바로 주소 동기화가 채운다.
  function leaveEntry() {
    pushNav("map");
    setEntryScreen(false);
    setPanel(previous => ({...previous, open: !narrow}));
  }
  function explore(preferences) {
    const entering = entryScreen;
    setMode("sale");
    if (entering) leaveEntry();
    setDongLock(null);
    setFilters(preferences ? preferenceFilters(preferences) : EMPTY_FILTERS);
    setConditionScope(preferences ? preferences.district : null);
    setPanel(previous => ({...previous, view: "list", open: entering ? !narrow : true}));
    if (preferences?.district) pickDistrict(preferences.district);
    else if (preferences) fitSeoulConditions();
  }
  async function saveComparison(name) {
    const action = {path: "/comparison-list", body: {name, months: horizon,
      items: compared.map(({complex_id, area_group}) => ({complex_id, area_group}))}, compare: true};
    if (!account.profile.username) {
      closeCompare(); requireLogin(action); return false;
    }
    const compatible = comparisonRequest(compared, horizon, name, account.profile);
    if (!compatible) {setNotice("현재는 두 단지 조합을 저장할 수 있어요."); return false;}
    const ok = await account.submit(compatible.path, compatible.body);
    if (ok) setNotice("비교 목록을 저장했어요. 내 집핏에서 다시 열 수 있어요.");
    return ok;
  }

  return <div className="app-shell">
    {window.JIPFIT_LOCAL_PREVIEW && <div className="local-preview-banner" role="status">
      <strong>로컬 화면 확인 모드</strong> · 거래·예측은 공개 서비스에서 조회하며 계정 저장은 이 실행 중에만 유지됩니다.<br/>
      테스트 로그인: <b>preview_user / preview-only-2026</b> · 가입 인증번호: <b>123456</b> · 실제 개인정보는 입력하지 마세요.
    </div>}
    {entryScreen && <Entry districts={districts} onExplore={explore} account={account} onLogout={logout}
      onAccount={() => {leaveEntry(); showView("account");}}/>}
    <header className="top-bar" hidden={entryScreen}>
      <div className="top-bar-start">
        <button type="button" className="menu-button" aria-label={railOpen ? "메뉴 접기" : "메뉴 펼치기"}
          aria-expanded={railOpen} aria-controls="side-rail"
          onClick={() => setRailOpen(open => !open)}>{narrow && railOpen ? "×" : "☰"}</button>
        <Brand onClick={returnToEntry}/>
      </div>
      <div id="top-search" className={"top-bar-search" + (searchOpen ? " open" : "")}>
        {!entryScreen && <SearchBar ref={searchRef} districts={districts} region={region} complexesOf={complexesOf} load={load}
          onPickDistrict={district => { showMapForRegion(); pickDistrict(district); }}
          onPickDong={(district, dong) => { showMapForRegion(); pickDong(district, dong); }}
          onPickComplex={complex => { setMode("sale"); goTo(complex.complex_id); }}/>}
      </div>
      <div className="top-bar-actions">
        <div className="top-account"><AccountActions account={account} onAccount={toggleAccount} onLogout={logout}
          active={accountOpen}/></div>
        <button type="button" className="top-icon search-toggle" aria-label={searchOpen ? "검색 접기" : "검색 펼치기"}
          aria-expanded={searchOpen} aria-controls="top-search" onClick={() => setSearchOpen(open => !open)}>
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="10.5" cy="10.5" r="6.5"/>
            <path d="M15.5 15.5 21 21"/></svg>
        </button>
        <button type="button" className="top-icon account-toggle" aria-label={account.profile.username ? "내 집핏" : "로그인"}
          aria-pressed={accountOpen} onClick={toggleAccount}>
          <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden="true"><circle cx="12" cy="8" r="3.5"/>
            <path d="M5 20c0-3.5 3.1-6 7-6s7 2.5 7 6"/></svg>
        </button>
      </div>
    </header>
    <div className="app" hidden={entryScreen} data-sheet={narrow && !panel.open ? "summary" : "full"} data-tray={trayOpen ? "true" : "false"} data-rail={railOpen ? "open" : "closed"} data-dong={dongShown ? "on" : "off"}>
    <SideRail expanded={railOpen} overlay={narrow || !roomy} current={railCurrent({mode, performanceOpen, view: panel.view})}
      onSelect={railSelect} onClose={closeRail}/>
    {mode === "renewal" && <div className="mode-overlay" hidden={!renewalVisible}><Personal embedded/></div>}
    <aside id="side-panel" inert={renewalVisible ? "" : undefined} className={"side-panel" + (panel.view === "detail" ? " detail" : "") + (panel.view === "filter" ? " filter-view" : "") + (panel.open ? "" : " closed")} aria-label="단지 패널">
      <button type="button" className="sheet-handle" aria-label={panel.open ? "하단 시트 요약으로 접기" : "하단 시트 전체 펼치기"}
        aria-expanded={panel.open} aria-controls="side-panel-content"
        onClick={() => setPanel(previous => ({...previous, open: !previous.open}))}>
        <span className="sheet-grip" aria-hidden="true"/>
      </button>
      {narrow && !panel.open && <p className="sheet-summary" aria-live="polite">{sheetSummary}</p>}
      <div className="panel-inner" id="side-panel-content">
        <div className="panel-head">
          <span className="panel-title">{PANEL_TITLES[panel.view]}</span>
          {panel.view === "account" && <button type="button" onClick={backFromAccount}>닫기</button>}
          <button type="button" className="panel-close" aria-label="패널 닫기"
            onClick={() => setPanel(p => ({...p, open: false}))}><span aria-hidden="true">×</span></button>
        </div>
        <div className="panel-body">
          <div ref={listPaneRef} className={paneClass("list")}>
            {conditionScope !== null && <p className="list-note" role="status">{conditionScope || "서울 전체"} 조건 검색 결과
              <button type="button" onClick={() => setConditionScope(null)}>지도 범위로 보기</button></p>}
            {stale && <p className="list-note" role="status">목록 자동 갱신에 실패해 이전 목록을 유지합니다.</p>}
            <AppliedFilters filters={filters} setFilters={setFilters}/>
            <DistrictSummary district={summaryDistrict} districts={districts} narrow={narrow}
              active={!entryScreen && (panel.open || !narrow)}/>
            {showBadges && !filters.onlyReady && <p className="list-note" role="status">
              매매가 예측 표시 중 · 예측 가능한 단지만 보여요</p>}
            <ComplexList dongName={dongLock?.dong} items={visibleList} shown={shown} onMore={() => setShown(n => n + LIST_STEP)}
              jeonseEnabled={jeonseEnabled} setJeonseEnabled={setJeonseEnabled}
              jeonseGrades={jeonseGrades} setJeonseGrades={setJeonseGrades}
              jeonseLoading={jeonseLoading} jeonseError={jeonseError} jeonseProgress={jeonseProgress} retryJeonse={retryJeonse}
              zoomedOut={zoomedOut} loading={listLoading}
              error={listError} retry={() => setAttempt(n => n + 1)} sort={sort} setSort={setSort}
              horizon={horizon} horizons={horizons} setHorizon={setHorizon}
              showBadges={showBadges} setShowBadges={setShowBadges} selectedId={selection?.complexId}
              onSelect={selectComplex} onHover={setHovered} compared={compared} onToggleCompare={toggleCompared}
              favoriteOf={favoriteOf} onToggleFavorite={toggleFavorite}
              onSearch={focusSearch} onOpenFilters={openFilters} onOpenDistrictPicker={openDistrictPicker}
              hasActiveConditions={conditionScope !== null || jeonseEnabled || activeFilters(effectiveFilters).length > 0}
              onResetConditions={resetConditions}/>
          </div>
          <div className={paneClass("filter")}>
            <FilterPanel filters={filters} setFilters={setFilters} districts={districts} scope={conditionScope}
              onScope={applyConditionScope} count={visibleList.length} zoomedOut={zoomedOut} loading={listLoading || jeonseLoading} onClose={closeFilters}/>
          </div>
          {selection && <div key={selection.complexId} className={paneClass("detail")}>
            {home ? <ComplexDetail initialArea={selection.initialArea} initialMonths={horizon} onMonthsChange={setHorizon} complex={selectedComplex} home={home} onBack={closeDetail}
                onChangeGroup={areaGroup => setSelection({complexId: selection.complexId, areaGroup})}
                comparedGroup={saved?.area_group} onToggleCompare={toggleCompared}
                forecastState={forecastState}
                showFacilities={showFacilities} setShowFacilities={toggleFacilities}
                report={report} onOpenPerformance={openPerformance}
                favorite={favorite} onToggleFavorite={() => toggleFavorite()}
                noteOpen={noteOpen && Boolean(account.profile.username)} onToggleNote={toggleNote}
                noteSlot={account.profile.username && <NoteEditor
                  key={JSON.stringify([account.profile.username, home.complex_id, currentNote])}
                  initial={currentNote} busy={account.busy} label={home.name + " 메모"}
                  save={text => account.submit("/note", {complex_id: home.complex_id, note: text})}/>}/>
              : <p className="list-note">{listError || "단지를 불러오는 중입니다."}
                <button type="button" onClick={closeDetail}>← 목록</button></p>}
          </div>}
          <div className={paneClass("account")}>
            <Account account={account} home={home} homes={allRows} resolveHome={resolveHome} onSelect={selectSaved}
              compared={compared} horizon={horizon} onOpenComparison={openSavedComparison} onAddCompared={toggleCompared}
              districts={districts} onApplyPreferences={explore}/>
          </div>
        </div>
      </div>
    </aside>
    <main className="map-area" inert={renewalVisible ? "" : undefined}>
      <DistrictMap complexes={visibleMap} districts={districts} districtCounts={jeonseEnabled ? undefined : districtCounts}
        selectedId={selection?.complexId} hoveredId={hovered} showBadges={showBadges} horizon={horizon}
        highlights={highlights} onCompare={(row, remove) => remove ? removeCompared(row) : toggleCompared(row)}
        explanation={showFacilities && panel.view === "detail" ? forecastState.data?.explanation : undefined}
        facilities={showFacilities && panel.view === "detail" ? selectedComplex?.facilities : undefined}
        onSelect={selectFromPin} onViewport={onViewport} onReady={onMapReady}/>
      <FilterBar filters={filters} setFilters={setFilters} onOpen={openFilters} compact={narrow}/>
      <DongSwitch dong={dongShown?.dong} locked={Boolean(dongLock)} onAll={() => setDongLock(null)}
        onDong={() => setDongLock(dongShown)}/>
      <MapLayers count={visibleList.length} zoomedOut={zoomedOut} loading={listLoading}
        showBadges={showBadges} setShowBadges={setShowBadges} jeonseEnabled={jeonseEnabled} setJeonseEnabled={setJeonseEnabled}
        facilitiesAvailable={Boolean(panel.view === "detail" && selectedComplex &&
          (selectedComplex.facilities || forecastState.data?.explanation))}
        showFacilities={showFacilities} setShowFacilities={toggleFacilities}/>
      <CompareTray items={compared} remove={removeCompared} expanded={trayOpen} onToggle={() => setTrayOpen(open => !open)}
        clear={() => setCompared([])} open={openCompare} months={horizon}/>
      {notice && <p className="toast" role="status">{notice}</p>}
    </main>
    {compareOpen && <Comparison items={compared} months={horizon} setMonths={setHorizon} remove={removeCompared}
      close={closeCompare} save={saveComparison} busy={account.busy} error={account.message} signedIn={Boolean(account.profile.username)}
      saveLimit={account.profile.username && !supportsComparisonLists(account.profile) ? 2 : 4}/>}
    {performanceOpen && <Performance close={closePerformance}/>}
    </div>
  </div>;
}

createRoot(document.getElementById("root")).render(<>{entry.get("personal") === "1" ? <Personal/> : <App/>}<HoverHint/></>);
