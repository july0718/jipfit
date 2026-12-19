function decimal(value) {
  if (typeof value === "number") return value;
  if (typeof value !== "string" || !/^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(value.trim())) return NaN;
  const number = Number(value);
  return number === 0 && /[1-9]/.test(value.split(/e/i)[0]) ? NaN : number;
}

export function scenario(amount, annualRate) {
  const principal = decimal(amount);
  const rate = decimal(annualRate);
  if (!Number.isFinite(principal) || principal <= 0) return { error: "기준금액은 0보다 큰 숫자로 입력하세요." };
  if (!Number.isFinite(rate) || rate < -100) return { error: "연변화율은 −100% 이상의 숫자로 입력하세요." };
  const factor = 1 + rate / 100;
  const three = principal * factor ** 3;
  const five = principal * factor ** 5;
  if (![three, five].every(n => Number.isFinite(n) && (n > 0 || rate === -100))) {
    return { error: "계산 범위를 벗어났습니다. 입력값을 확인하세요." };
  }
  return { principal, rate, three, five };
}

const text = value => typeof value === "string" && value.trim().length > 0;
const observed = (date, cutoff) => typeof date === "string" && /^\d{4}-\d{2}-\d{2}$/.test(date) &&
  date <= cutoff && Number.isFinite(Date.parse(date)) && new Date(date).toISOString().startsWith(date);

export function buildingAge(rows, complexId, cutoff) {
  if (!Array.isArray(rows) || rows.length !== 1) return null;
  const row = rows[0];
  if (!text(complexId) || row?.complex_id !== complexId || !text(row.source) || !observed(row.as_of, cutoff) ||
      !/^[1-9]\d{3}$/.test(row.built) || Number(row.built) > Number(row.as_of.slice(0, 4))) return null;
  const current = Number(cutoff.slice(0, 4)) - Number(row.built);
  return { ...row, current, five: current + 5, ten: current + 10 };
}

// Resolve revisions known on the reference date before checking eligibility.
export function officialSchedules(rows, region, cutoff) {
  if (!Array.isArray(rows) || !text(region)) return [];
  const projects = new Map();
  for (const row of rows) {
    if (!text(row?.project_id)) continue;
    const change = row.changed || row.published;
    const previous = projects.get(row.project_id);
    if (!observed(change, "9999-12-31") ||
        (change <= cutoff && (!observed(row.published, change)))) {
      projects.set(row.project_id, null);
    } else if (change <= cutoff && previous !== null) {
      if (!previous || previous.change < change) projects.set(row.project_id, { change, row });
      else if (previous.change === change) previous.row = null;
    }
  }
  return [...projects.values()].flatMap(item => {
    const row = item?.row;
    if (!row || row.official !== true || row.region !== region || !text(row.source) ||
        !observed(row.checked, cutoff) || row.checked < item.change) return [];
    if (row.status === "cancelled") {
      return [{ project_id: row.project_id, status: row.status, source: row.source, checked: row.checked }];
    }
    return row.status === "scheduled" && observed(row.month + "-01", "9999-12-31") &&
      row.month >= cutoff.slice(0, 7) && Number.isSafeInteger(row.units) && row.units > 0 ? [row] : [];
  });
}

export function verifiedDistance(row, sources, kind, cutoff = new Date().toISOString().slice(0, 10)) {
  if (!Array.isArray(row) || typeof row[0] !== "string" || !row[0].trim() ||
      !Number.isFinite(row[2]) || row[2] < 0 || !Array.isArray(sources)) return null;
  const pattern = kind === "station" ? /지하철역 좌표정보|역사마스터/ : /학교 명부|학교 좌표/;
  const source = sources.find(label => {
    if (typeof label !== "string" || !pattern.test(label)) return false;
    const date = label.match(/\b20\d{2}-(?:0[1-9]|1[0-2])(?:-\d{2})?(?![-\d])/i)?.[0];
    if (!date || !Number.isFinite(Date.parse(date))) return false;
    return date <= cutoff && new Date(date).toISOString().startsWith(date);
  });
  return source ? { name: row[0], meters: row[2], source } : null;
}
