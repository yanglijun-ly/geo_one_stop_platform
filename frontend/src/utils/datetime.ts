import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';

dayjs.extend(utc);

const HAS_TZ = /[zZ]|[+-]\d{2}:\d{2}$/;

/** API 时间为 UTC；无时区后缀的历史数据也按 UTC 解析后转本地展示。 */
export function parseApiDateTime(value: string | null | undefined) {
  if (!value) return null;
  return HAS_TZ.test(value) ? dayjs(value) : dayjs.utc(value).local();
}

export function formatDateTime(
  value: string | null | undefined,
  pattern = 'YYYY-MM-DD HH:mm',
): string {
  const parsed = parseApiDateTime(value);
  return parsed ? parsed.format(pattern) : '-';
}
