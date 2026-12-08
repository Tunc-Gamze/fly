import { ArrowRight, Check, LoaderCircle } from "lucide-react";
import type { DiscoveryResult } from "./types";

type Props = {
  result: DiscoveryResult;
  busy: boolean;
  expanding: boolean;
  matchesSearch: boolean;
  onExpand: () => void;
};

export function DiscoveryProgress({
  result,
  busy,
  expanding,
  matchesSearch,
  onExpand,
}: Props) {
  const { coverage } = result;
  const format = (date: string) =>
    new Date(date + "T12:00:00").toLocaleDateString("tr-TR", {
      day: "numeric",
      month: "long",
      year: "numeric",
    });
  return (
    <div className="discovery-progress panel" aria-busy={expanding}>
      <div className="coverage-copy" role="status" aria-live="polite">
        <small>
          {format(result.startDate)} – {format(result.endDate)}
        </small>
        <strong>
          {coverage.totalDates} günün {coverage.searchedDates.length}'i kontrol
          edildi
        </strong>
        <progress
          aria-label="Tarih keşfi kapsamı"
          max={coverage.totalDates}
          value={coverage.searchedDates.length}
        />
        <p>
          {expanding
            ? "Yeni tarihler kontrol ediliyor; bulunan uçuşlar aşağıda."
            : !coverage.canExpand
              ? "Seçilen aralıktaki tüm tarihler kontrol edildi."
              : `${coverage.remainingDates} tarih henüz kontrol edilmedi. Uygun günlerin çevresini ve diğer tarihleri keşfet.`}
        </p>
        {coverage.staleDates.length > 0 && (
          <p className="stale-note">
            {coverage.staleDates.length} günün fiyatı eski olabilir. Güncel
            fiyat için takvimden o günü seç.
          </p>
        )}
        {!matchesSearch && (
          <p>Arama alanları değişti. Yeni seçimlerin için önce arama yap.</p>
        )}
      </div>
      <button
        type="button"
        className="primary expand-button"
        disabled={busy || !matchesSearch || !coverage.canExpand}
        onClick={onExpand}
      >
        {expanding ? (
          <LoaderCircle size={18} className="spin" />
        ) : coverage.canExpand ? (
          <ArrowRight size={18} />
        ) : (
          <Check size={18} />
        )}
        {expanding
          ? "Tarihler taranıyor…"
          : coverage.canExpand
            ? "Daha fazla tarih tara"
            : "Tüm tarihler kontrol edildi"}
      </button>
    </div>
  );
}
