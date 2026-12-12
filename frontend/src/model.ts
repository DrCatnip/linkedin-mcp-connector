export function count(text: string) {
  return Array.from(text.trim()).length;
}
export function matches(
  status: string,
  date: string,
  text: string,
  filter: string,
  day: string,
  query: string,
) {
  return (
    (!filter || status === filter) &&
    (!day || day === date) &&
    text.toLowerCase().includes(query.trim().toLowerCase())
  );
}
export function monday(day: string, offset = 0) {
  const d = new Date(day + "T00:00:00Z");
  d.setUTCDate(d.getUTCDate() - ((d.getUTCDay() + 6) % 7) + 7 * offset);
  return Array.from({ length: 7 }, (_, i) =>
    new Date(d.getTime() + i * 86400000).toISOString().slice(0, 10),
  );
}
