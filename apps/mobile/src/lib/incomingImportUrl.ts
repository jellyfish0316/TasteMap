const IMPORT_HOST = "import";

export function getImportUrlFromLink(link: string): string | null {
  try {
    const parsed = new URL(link);
    if (parsed.protocol !== "tastemap:") return null;
    if (parsed.hostname && parsed.hostname !== IMPORT_HOST) return null;

    const value = parsed.searchParams.get("url")?.trim();
    if (!value) return null;

    const source = new URL(value);
    if (source.protocol !== "http:" && source.protocol !== "https:") return null;
    return source.toString();
  } catch {
    return null;
  }
}
