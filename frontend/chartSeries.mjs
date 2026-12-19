// Pure chart helpers. Session C fills in monthlySeries, seriesExtremes and commonBase.
export function monthNum(ym) {
  const [year, month] = ym.split("-").map(Number);
  return year * 12 + month;
}

export const monthLabel = t => Math.floor((t - 1) / 12) + "-" + String((t - 1) % 12 + 1).padStart(2, "0");

export const monthlySeries = () => [];
export const seriesExtremes = () => null;
export const commonBase = () => null;
