export async function api<T>(path: string, body: unknown): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 260000);
  try {
    const res = await fetch("/api/" + path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: controller.signal,
    });
    const data = await res.json();
    if (!res.ok)
      throw new Error(
        typeof data.detail === "string" ? data.detail : "Arama tamamlanamadı.",
      );
    return data;
  } catch (e) {
    if (e instanceof TypeError || e instanceof SyntaxError)
      throw new Error(
        "Sunucuya ulaşılamadı veya yanıt okunamadı. Backend’in çalıştığını kontrol edip tekrar deneyin.",
      );
    if (e instanceof Error && e.name === "AbortError")
      throw new Error(
        "Arama beklenenden uzun sürdü. Tekrar deneyin; tamamlanan tarihler önbellekten alınır.",
      );
    throw e;
  } finally {
    clearTimeout(timer);
  }
}
