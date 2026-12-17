// Pure paging for the detail view's trade history: ten rows per page.
export const TRADE_PAGE_SIZE = 10;

const pageSizeOf = size => Math.max(1, Math.floor(Number(size) || TRADE_PAGE_SIZE));

export function tradePageCount(rows, size = TRADE_PAGE_SIZE) {
  return Math.max(1, Math.ceil((rows?.length || 0) / pageSizeOf(size)));
}

// Rows of the requested page; a page outside the list is clamped to the first or last page.
export function tradePage(rows, page, size = TRADE_PAGE_SIZE) {
  const list = rows || [];
  const width = pageSizeOf(size);
  const current = Math.min(Math.max(0, Math.floor(Number(page) || 0)), tradePageCount(list, width) - 1);
  return list.slice(current * width, (current + 1) * width);
}
