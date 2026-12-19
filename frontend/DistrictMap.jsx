import React, { useEffect, useRef, useState } from "react";
import { facilityMarker, facilityPlaces } from "./nearbyPlaces.mjs";
import MapHoverCard, { homeCard } from "./MapHoverCard";
import { ALL_PINS_ZOOM, DISTRICT_ZOOM, circleRadius, fitView, insideBounds, mapPins, screenPoint, viewBounds } from "./mapData";
import {
  changeTone, formatChange, formatEok, horizonLabel,
  markerGroup, pickReturn
} from "./display.mjs";
import { markerClick, pinAriaLabel, pinCompareSpec, pinForecastLabel, pinPyeongLine, pinShape, pinZIndex } from "./mapHighlights.mjs";

// Gwangjin, until the district bounds arrive.
const START = {center: [37.5495, 127.086], zoom: 14};

let sdk;
export function loadMaps() {
  if (window.naver?.maps?.Map) return Promise.resolve(window.naver.maps);
  if (!sdk) {
    sdk = new Promise((resolve, reject) => {
      const script = document.createElement("script");
      let poll;
      const deadline = setTimeout(() => fail("지도 SDK 준비 시간 초과"), 12000);
      function clearTimers() {
        clearInterval(poll);
        clearTimeout(deadline);
      }
      function fail(message) {
        clearTimers();
        reject(new Error(message));
      }
      function checkReady() {
        const maps = window.naver?.maps;
        if (maps?.Map && maps.Marker && maps.LatLng && maps.Point && maps.Event) {
          clearTimers();
          resolve(maps);
        }
      }
      script.src = "https://oapi.map.naver.com/openapi/v3/maps.js?ncpKeyId=" +
        encodeURIComponent(window.NAVER_MAP_CLIENT_ID);
      script.onload = checkReady;
      script.onerror = () => fail("지도 스크립트 연결 실패");
      poll = setInterval(checkReady, 50);
      document.head.appendChild(script);
    });
  }
  return sdk;
}

// One description per pin, shared by the Naver markers and the coordinate map.
// `anchor` is the point of the pin, in its own pixels, that sits on the coordinate.
export function describePin(pin, selectedId, hoveredId, {showBadges, horizon, districtCounts} = {}) {
  if (pin.district) {
    const count = districtCounts?.[pin.district.name];
    const lines = count != null
      ? [["b", pin.district.name], ["small", count.toLocaleString("ko-KR") + "개 단지"]]
      : [["b", pin.district.name]];
    const ariaLabel = count != null
      ? `${pin.district.name} · ${count.toLocaleString("ko-KR")}개 단지 확대`
      : pin.district.name + " 확대";
    return {className: "district-pin" + (count != null ? " with-count" : ""), lines, ariaLabel,
      anchor: count != null ? [52, 22] : [38, 17]};
  }
  const selected = pin.complex_id === selectedId;
  const state = (selected ? " selected" : "") +
    (pin.complex_id === hoveredId || pin.ids?.includes(hoveredId) ? " hovered" : "");
  if (pin.count) {
    // A count circle: only the number is written; the name says what pressing does. The pressable box is at least
    // 44px even when the drawn circle is smaller.
    const diameter = Math.round(2 * (pin.radius ?? circleRadius(pin.count)));
    const box = Math.max(diameter, 44);
    const label = `${pin.count.toLocaleString("ko-KR")}개 단지, 눌러서 확대`;
    return {className: "cluster-pin cluster-circle" + (pin.count >= 100 ? " big" : "") + state,
      lines: [["b", pin.count.toLocaleString("ko-KR")]], ariaLabel: label,
      anchor: [box / 2, box / 2], circle: {diameter, box}};
  }
  if (pin.highlight) {
    const group = pin.group;
    const lines = [["span", pin.name], ["b", formatEok(group?.marker_price_manwon)], ["small", pinPyeongLine(group)]];
    if (pin.highlight.favorite) lines.push(["em", "♥", "pin-mark favorite"]);
    const className = "price-pin highlight" + (pin.highlight.favorite ? " favorite" : "") +
      (pin.highlight.number != null ? " compared" : "") + state;
    const ariaLabel = pinAriaLabel({name: pin.name, group, selected,
      favorite: pin.highlight.favorite, number: pin.highlight.number});
    return withJeonseBadge({className, lines, ariaLabel, anchor: [39, 58], highlight: true,
      compare: pinCompareSpec(pin)}, pin.jeonse);
  }
  const group = markerGroup(pin.groups);
  const lines = [["span", pin.name], ["b", formatEok(group?.marker_price_manwon)], ["small", pinPyeongLine(group)]];
  const shownReturn = pickReturn(group?.returns, horizon);
  const change = showBadges && shownReturn ? shownReturn.value : null;
  let forecastText = null;
  if (change != null) {
    const tone = changeTone(change) || "flat";
    const arrow = tone === "up" ? "▲" : tone === "down" ? "▼" : "";
    // The visible badge keeps its wording; the accessible name spells the forecast out.
    forecastText = pinForecastLabel(shownReturn.months, change);
    lines.push(["em", `${horizonLabel(shownReturn.months)} ${arrow}${formatChange(change)}`, "pin-badge " + tone]);
  }
  const ariaLabel = pinAriaLabel({name: pin.name, group, forecast: forecastText, selected});
  return withJeonseBadge({className: "price-pin" + (change != null ? " has-badge" : "") + state, lines, ariaLabel,
    anchor: [39, change != null ? 74 : 58], compare: pinCompareSpec(pin)}, pin.jeonse);
}

// Every price pin gets its house outline from its final class list: the width and height follow the
// badge and the jeonse badge, and the colour follows selected / hovered.
function withShape(description) {
  const names = description.className.split(" ");
  if (!names.includes("price-pin")) return description;
  const shape = pinShape({jeonse: names.includes("has-jeonse"), badge: names.includes("has-badge"),
    selected: names.includes("selected"), hovered: names.includes("hovered")});
  return {...description, shape};
}

function withJeonseBadge(description, jeonse) {
  if (!jeonse) return withShape(description);
  const {exclusive_m2, grade, zero_active_notice, zero_active_message} = jeonse;
  const label = `전세 ${exclusive_m2}㎡ · ${grade}` + (zero_active_notice ? " ⚠" : "");
  const explanation = label + (zero_active_notice ? " " + zero_active_message : "");
  return withShape({...description, className: description.className + " has-jeonse",
    anchor: [55, description.anchor[1] + 18],
    ariaLabel: description.ariaLabel ? description.ariaLabel + ", " + explanation : description.ariaLabel,
    lines: [...description.lines, ["em", label, "jeonse-badge", {
      "data-jeonse-area": exclusive_m2, "data-jeonse-grade": grade, role: "img", "aria-label": explanation
    }]]});
}

function element(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text != null) node.textContent = text;
  return node;
}

// The compare control's class, text and name. The Naver marker holds it inside the pin; the coordinate map
// draws it as a second button next to the pin button (a button never sits inside a button).
export function compareControl(compare) {
  if (!compare) return null;
  return {className: "pin-compare " + (compare.compared ? "compared" : "add"),
    text: compare.compared ? String(compare.number) : "+", label: compare.label};
}

// The house outline of a price pin: a picture behind the text, not part of the pin's box.
function shapeImage(shape) {
  const image = element("img", "pin-shape");
  image.setAttribute("src", shape.src);
  image.setAttribute("width", String(shape.width));
  image.setAttribute("height", String(shape.full));
  image.setAttribute("alt", "");
  image.setAttribute("aria-hidden", "true");
  return image;
}

export const circleStyle = ({diameter, box}) => `--d:${diameter}px;width:${box}px;height:${box}px`;

// `tip` is the key the hover card finds this marker by.
export function markerContent({className, lines, ariaLabel, compare, shape, circle}, tip) {
  const card = element("div", className);
  if (tip) card.setAttribute("data-tip", tip);
  if (circle) card.setAttribute("style", circleStyle(circle));
  if (shape) card.appendChild(shapeImage(shape));
  // The Naver marker has no native button; this name is what assistive tech reads for the same pin.
  if (ariaLabel) {
    card.setAttribute("aria-label", ariaLabel);
    card.setAttribute("role", "button");
  }
  for (const [tag, text, cls, attributes] of lines) {
    const line = element(tag, cls || "", text);
    if (attributes) for (const [name, value] of Object.entries(attributes)) line.setAttribute(name, value);
    card.appendChild(line);
  }
  const control = compareControl(compare);
  if (control) {
    const button = element("button", control.className, control.text);
    button.setAttribute("type", "button");
    button.setAttribute("aria-label", control.label);
    card.appendChild(button);
  }
  return card.outerHTML;
}

function facilityContent(item, tip) {
  const marker = facilityMarker(item);
  const node = element("span", "facility-marker"), icon = element("img");
  node.setAttribute("data-type", marker.type);
  node.setAttribute("data-tip", tip);
  icon.setAttribute("src", marker.src);
  icon.setAttribute("alt", marker.kind);
  node.append(icon, element("b", null, marker.label), element("small", null, marker.distance));
  return node.outerHTML;
}

function FacilityMarker({ item, tip, style }) {
  const marker = facilityMarker(item);
  return <span className="facility-marker" data-type={marker.type} data-tip={tip} style={style}>
    <img src={marker.src} alt={marker.kind}/><b>{marker.label}</b><small>{marker.distance}</small></span>;
}

const NO_HIGHLIGHTS = [];
const PLACE_TIP = "place:";

// The box of a marker inside the map. The roof of a home pin stands 14px above its box and the tail 6px below.
function tipAnchor(marker, box) {
  const m = marker.getBoundingClientRect(), b = box.getBoundingClientRect();
  const home = marker.classList.contains("price-pin");
  return {left: m.left - b.left, right: m.right - b.left, top: m.top - b.top - (home ? 14 : 0), bottom: m.bottom - b.top + (home ? 6 : 0)};
}

// Pins and circles are worked out from every loaded complex and kept until the complexes, the zoom, the selection
// or the highlights change, so moving the map or hovering a row never regroups them.
export function createPinCache() {
  let key = null, value = [];
  return (complexes, districts, zoom, selectedId, highlights) => {
    const next = [complexes, districts, zoom, selectedId, highlights];
    if (key && key.every((part, i) => part === next[i])) return value;
    key = next;
    value = mapPins(complexes, districts, zoom, selectedId, highlights);
    return value;
  };
}

// The view widened by a tenth on every side, so a circle or pin just outside the edge is already there.
export function paddedBounds([south, west, north, east]) {
  const lat = (north - south) * 0.1, lng = (east - west) * 0.1;
  return [south - lat, west - lng, north + lat, east + lng];
}
export const visiblePins = (pins, bounds) =>
  pins.filter(pin => pin.district || insideBounds(pin, paddedBounds(bounds)));

// The map stays mounted for the life of the page, so its position and zoom survive panel changes.
function DistrictMap({ complexes, districts, districtCounts, selectedId, hoveredId, showBadges, horizon, facilities, explanation, highlights = NO_HIGHLIGHTS, onSelect, onCompare, onViewport, onReady }) {
  const box = useRef(null);
  const canvas = useRef(null);
  const instance = useRef(null);
  const redraw = useRef(null);
  const [maps, setMaps] = useState(null);
  const [failure, setFailure] = useState("");
  const [view, setView] = useState(START);
  const [size, setSize] = useState([0, 0]);
  const [tip, setTip] = useState(null);
  const tipTimer = useRef(null);
  const shownPins = useRef([]);
  const pinCache = useRef(null);
  if (!pinCache.current) pinCache.current = createPinCache();
  const viewRef = useRef(view);
  viewRef.current = view;
  const target = useRef(null);
  // A move requested while the map box has no size (hidden behind the start screen) is applied again once it has one;
  // otherwise the fit is computed for a 0×0 map and opens at the widest zoom.
  const pending = useRef(null);
  const props = useRef(null);
  props.current = {complexes, districts, districtCounts, selectedId, hoveredId, showBadges, horizon, highlights, onSelect, onCompare, onViewport};

  // Movements requested by the parent. They also update the coordinate view, which takes over on failure.
  function apply(map, next) {
    const api = window.naver.maps;
    if (next.bounds) {
      const [south, west, north, east] = next.bounds;
      map.fitBounds(new api.LatLngBounds(new api.LatLng(south, west), new api.LatLng(north, east)));
      if (map.getZoom() < next.minZoom) map.setZoom(next.minZoom);
      if (map.getZoom() > next.maxZoom) map.setZoom(next.maxZoom);
      // fitBounds 직후의 setZoom은 중심을 이전 위치로 되돌릴 때가 있다(낮은 모바일 지도에서 다른 구가 열리던 원인).
      map.setCenter(new api.LatLng((south + north) / 2, (west + east) / 2));
    } else {
      map.setCenter(new api.LatLng(next.center[0], next.center[1]));
      map.setZoom(next.zoom);
    }
  }
  // A district opens into its complexes and a cluster two levels closer.
  function open(pin, zoom) {
    if (pin.district) move({bounds: pin.district.bounds, minZoom: DISTRICT_ZOOM + 1, maxZoom: 18});
    else if (pin.count) move({bounds: pin.bounds || [pin.latitude, pin.longitude, pin.latitude, pin.longitude],
      minZoom: Math.min(ALL_PINS_ZOOM, zoom + 1), maxZoom: ALL_PINS_ZOOM});
    else props.current.onSelect(pin);
  }
  function move(next) {
    target.current = next;
    pending.current = box.current?.clientWidth && box.current?.clientHeight ? null : next;
    const width = box.current?.clientWidth || 800, height = box.current?.clientHeight || 600;
    if (next.bounds) {
      const fitted = fitView(next.bounds, width, height);
      setView({center: fitted.center, zoom: Math.min(Math.max(fitted.zoom, next.minZoom), next.maxZoom)});
    } else setView({center: next.center, zoom: next.zoom});
    if (instance.current) apply(instance.current, next);
  }

  useEffect(() => {
    onReady({
      fitBounds: (bounds, minZoom = 0, maxZoom = 18) => move({bounds, minZoom, maxZoom}),
      focus: (latitude, longitude, zoom) => move({center: [latitude, longitude], zoom})
    });
  }, [onReady]);

  // One listener for both maps: the Naver markers are plain elements inside this box too. The first card waits a
  // moment so that crossing the map stays quiet; the next one follows at once.
  function hideTip() {
    clearTimeout(tipTimer.current);
    setTip(null);
  }
  function showTip(target, wait) {
    clearTimeout(tipTimer.current);
    const control = target.closest?.(".pin-compare"), marker = control || target.closest?.("[data-tip]");
    if (!marker) return setTip(null);
    const next = () => marker.isConnected && box.current && setTip({key: control ? null : marker.getAttribute("data-tip"),
      text: control ? control.getAttribute("aria-label") : null, anchor: tipAnchor(marker, box.current)});
    if (wait) tipTimer.current = setTimeout(next, 120);
    else next();
  }
  useEffect(() => () => clearTimeout(tipTimer.current), []);
  useEffect(hideTip, [view, size, selectedId, facilities, explanation]);

  useEffect(() => {
    let active = true;
    window.navermap_authFailure = () => {
      if (active) setFailure("네이버 지도 인증 실패");
    };
    loadMaps().then(api => {
      if (active) setMaps(api);
    }).catch(error => { if (active) setFailure(previous => previous || error.message); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const observer = new ResizeObserver(([entry]) => {
      const {width, height} = entry.contentRect;
      setSize([Math.round(width), Math.round(height)]);
    });
    observer.observe(box.current);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!maps || failure) return;
    const [lat, lng] = viewRef.current.center;
    const map = new maps.Map(canvas.current, {
      center: new maps.LatLng(lat, lng), zoom: viewRef.current.zoom, zoomControl: true,
      zoomControlOptions: {position: maps.Position.RIGHT_CENTER}
    });
    instance.current = map;
    if (target.current) apply(map, target.current);
    const markers = new Map();
    let frame = null;
    function remove({marker, listener}) {
      maps.Event.removeListener(listener);
      marker.setMap(null);
    }
    function render() {
      frame = null;
      if (!window.naver?.maps) return;
      const bounds = map.getBounds();
      if (!bounds) return;
      const {complexes, districts, districtCounts, selectedId, hoveredId, showBadges, horizon, highlights, onViewport} = props.current;
      const sw = bounds.getSW(), ne = bounds.getNE(), center = map.getCenter(), zoom = map.getZoom();
      onViewport({bounds: [sw.lat(), sw.lng(), ne.lat(), ne.lng()], zoom, center: [center.lat(), center.lng()]});
      setView(previous => previous.zoom === zoom && previous.center[0] === center.lat() &&
        previous.center[1] === center.lng() ? previous : {center: [center.lat(), center.lng()], zoom});
      const pins = visiblePins(pinCache.current(complexes, districts, zoom, selectedId, highlights),
        [sw.lat(), sw.lng(), ne.lat(), ne.lng()]);
      shownPins.current = pins;
      const shown = new Set(pins.map(pin => pin.complex_id));
      for (const [id, entry] of markers) {
        if (!shown.has(id)) {
          remove(entry);
          markers.delete(id);
        }
      }
      for (const pin of pins) {
        const id = pin.complex_id;
        const description = describePin(pin, selectedId, hoveredId, {showBadges, horizon, districtCounts});
        const content = markerContent(description, id);
        // One stacking order for both maps: hovered > selected > favorite/compare > ordinary.
        const zIndex = pinZIndex(pin, selectedId, hoveredId);
        const signature = JSON.stringify([pin.latitude, pin.longitude, content, zIndex]);
        const existing = markers.get(id);
        if (existing?.signature === signature) {
          existing.pin = pin;
          continue;
        }
        if (existing) remove(existing);
        const position = new maps.LatLng(pin.latitude, pin.longitude);
        const marker = new maps.Marker({
          map, position,
          zIndex,
          icon: {content, anchor: new maps.Point(...description.anchor)}
        });
        const entry = {marker, pin, signature};
        entry.listener = maps.Event.addListener(marker, "click", event => markerClick(event, entry.pin, {
          onCompare: (row, remove) => props.current.onCompare?.(row, remove),
          onOpen: () => open(entry.pin, map.getZoom())
        }));
        markers.set(id, entry);
      }
    }
    function schedule() {
      if (frame === null) frame = requestAnimationFrame(render);
    }
    redraw.current = schedule;
    const idle = maps.Event.addListener(map, "idle", schedule);
    schedule();
    return () => {
      redraw.current = null;
      instance.current = null;
      if (frame !== null) cancelAnimationFrame(frame);
      // After an authentication failure the SDK may already have torn itself down.
      try {
        maps.Event.removeListener(idle);
        markers.forEach(remove);
        map.destroy?.();
      } catch { /* The coordinate map replaces it either way. */ }
    };
  }, [maps, failure]);

  useEffect(() => { redraw.current?.(); }, [complexes, districts, districtCounts, selectedId, hoveredId, showBadges, horizon, highlights]);

  useEffect(() => {
    if (!size[0] || !size[1]) return;
    if (instance.current) instance.current.setSize(new window.naver.maps.Size(size[0], size[1]));
    if (pending.current) {
      const next = pending.current;
      pending.current = null;
      move(next);
    }
    redraw.current?.();
  }, [size, maps]);

  useEffect(() => {
    if (!maps || failure || !instance.current || (!facilities && !explanation)) return;
    const markers = facilityPlaces(facilities, explanation).map((place, i) => new maps.Marker({
      map: instance.current, position: new maps.LatLng(place[3], place[4]), zIndex: 3,
      icon: {content: facilityContent(place, PLACE_TIP + i)}
    }));
    return () => markers.forEach(marker => marker.setMap(null));
  }, [maps, failure, facilities, explanation]);

  const [width, height] = size;
  const bounds = failure && width && height ? viewBounds(view, width, height) : null;
  const boundsKey = bounds ? JSON.stringify([bounds, view]) : "";
  useEffect(() => {
    if (bounds) props.current.onViewport({bounds, zoom: view.zoom, center: view.center});
  }, [boundsKey]);

  const place = (latitude, longitude) => {
    const [x, y] = screenPoint(latitude, longitude, view, width, height);
    return {left: x + "px", top: y + "px"};
  };
  const pins = bounds ? visiblePins(pinCache.current(complexes, districts, view.zoom, selectedId, highlights), bounds) : [];
  if (bounds) shownPins.current = pins;
  const zoomBy = step => move({center: view.center, zoom: Math.max(6, Math.min(18, view.zoom + step))});

  // The card is built from the pin as it is now, so it follows the forecast and jeonse switches.
  function tipCard() {
    if (!tip) return null;
    if (tip.text) return {text: tip.text};
    if (tip.key.startsWith(PLACE_TIP)) {
      const facility = facilityPlaces(facilities, explanation)[Number(tip.key.slice(PLACE_TIP.length))];
      return facility && {facility, from: complexes?.find(c => c.complex_id === selectedId)?.name};
    }
    const pin = shownPins.current.find(item => item.complex_id === tip.key);
    if (!pin) return null;
    if (pin.district || pin.count) return {text: describePin(pin, null, null, {districtCounts}).ariaLabel};
    return {home: homeCard(pin, complexes?.find(c => c.complex_id === pin.complex_id), {showBadges, horizon})};
  }
  const card = tipCard();

  return <div ref={box} className="map-box" onPointerLeave={hideTip} onPointerDownCapture={hideTip} onWheelCapture={hideTip}
    onPointerOverCapture={event => { if (event.pointerType !== "touch" && !event.buttons) showTip(event.target, !tip); }}
    onFocusCapture={event => { if (event.target.matches(":focus-visible")) showTip(event.target, false); }} onBlurCapture={hideTip}>
    <div ref={canvas} className="district-map" aria-label="단지 지도"/>
    {failure ? <div className="coordinate-map" aria-label="단지 좌표 지도">
      <p className="map-status">좌표 지도 · {failure}</p>
      {pins.map(pin => {
        const {className, lines, ariaLabel, compare, shape, circle} = describePin(pin, selectedId, hoveredId, {showBadges, horizon, districtCounts});
        const control = compareControl(compare);
        const style = {...place(pin.latitude, pin.longitude), zIndex: pinZIndex(pin, selectedId, hoveredId),
          ...(circle ? {"--d": circle.diameter + "px", width: circle.box, height: circle.box} : {})};
        const pinButton = <button key={pin.complex_id} type="button" className={className} data-tip={pin.complex_id}
          data-complex-id={!pin.count && !pin.district ? pin.complex_id : undefined}
          data-member-ids={pin.count ? JSON.stringify(pin.ids) : undefined}
          aria-label={ariaLabel}
          style={control ? undefined : style}
          onClick={() => open(pin, view.zoom)}>
          {shape && <img className="pin-shape" src={shape.src} width={shape.width} height={shape.full} alt="" aria-hidden="true"/>}
          {lines.map(([Tag, text, cls, attributes], i) => <Tag key={Tag + i} className={cls} {...attributes}>{text}</Tag>)}</button>;
        if (!control) return pinButton;
        // Two sibling buttons in one slot: the pin and its compare control.
        return <div key={pin.complex_id} className="pin-slot" style={style}>
          {pinButton}
          <button type="button" className={control.className + (className.includes("has-jeonse") ? " has-jeonse" : "")}
            data-complex-id={pin.complex_id} aria-label={control.label}
            onClick={() => props.current.onCompare?.(compare.row, compare.compared)}>{control.text}</button>
        </div>;
      })}
      {bounds && facilityPlaces(facilities, explanation).map((item, i) =>
        <FacilityMarker key={i} item={item} tip={PLACE_TIP + i} style={place(item[3], item[4])}/>)}
      <div className="map-zoom">
        <button type="button" aria-label="지도 확대" onClick={() => zoomBy(1)}>+</button>
        <button type="button" aria-label="지도 축소" onClick={() => zoomBy(-1)}>−</button>
      </div>
    </div>
      : !maps && <p className="map-status">지도를 불러오는 중입니다.</p>}
    {card && <MapHoverCard anchor={tip.anchor} size={size} {...card}/>}
  </div>;
}

export default React.memo(DistrictMap);
