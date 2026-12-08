interface PixelLoaderProps {
  label?: string;
  compact?: boolean;
}

/**
 * Retro 8-bit stepped pixel scanner loader.
 */
export function PixelLoader({
  label = "SCANNING TELEMETRY...",
  compact = false,
}: PixelLoaderProps) {
  return (
    <div
      className={`pixel-loader ${compact ? "pixel-loader--compact" : "glass-card"}`}
      role="status"
      aria-live="polite"
    >
      <div className="pixel-loader-blocks" aria-hidden="true">
        <span className="pixel-loader-block" />
        <span className="pixel-loader-block" />
        <span className="pixel-loader-block" />
        <span className="pixel-loader-block" />
        <span className="pixel-loader-block" />
        <span className="pixel-loader-block" />
      </div>
      <span className="pixel-loader-label">{label}</span>
    </div>
  );
}
