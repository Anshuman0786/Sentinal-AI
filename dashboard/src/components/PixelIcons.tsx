import type { ReactNode } from "react";

interface IconProps {
  size?: number;
  className?: string;
}

function PixelIcon({ size = 16, className = "", children }: IconProps & { children: ReactNode }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 16 16"
      fill="none"
      shapeRendering="crispEdges"
      className={className}
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

/** 8-bit pixel alert triangle/diamond icon */
export function PixelAlertIcon(props: IconProps) {
  return (
    <PixelIcon {...props}>
      <rect x="7" y="2" width="2" height="2" fill="currentColor" />
      <rect x="5" y="4" width="6" height="2" fill="currentColor" opacity="0.25" />
      <rect x="4" y="4" width="2" height="2" fill="currentColor" />
      <rect x="10" y="4" width="2" height="2" fill="currentColor" />
      <rect x="3" y="6" width="2" height="4" fill="currentColor" />
      <rect x="11" y="6" width="2" height="4" fill="currentColor" />
      <rect x="2" y="10" width="2" height="3" fill="currentColor" />
      <rect x="12" y="10" width="2" height="3" fill="currentColor" />
      <rect x="3" y="13" width="10" height="2" fill="currentColor" />
      <rect x="7" y="6" width="2" height="4" fill="currentColor" />
      <rect x="7" y="11" width="2" height="1" fill="currentColor" />
    </PixelIcon>
  );
}

/** 8-bit pixel terminal prompt icon */
export function PixelTerminalIcon(props: IconProps) {
  return (
    <PixelIcon {...props}>
      <rect x="1" y="2" width="14" height="2" fill="currentColor" />
      <rect x="1" y="4" width="2" height="8" fill="currentColor" />
      <rect x="13" y="4" width="2" height="8" fill="currentColor" />
      <rect x="1" y="12" width="14" height="2" fill="currentColor" />
      <rect x="4" y="6" width="2" height="1" fill="currentColor" />
      <rect x="5" y="7" width="2" height="1" fill="currentColor" />
      <rect x="4" y="8" width="2" height="1" fill="currentColor" />
      <rect x="8" y="9" width="4" height="1" fill="currentColor" />
    </PixelIcon>
  );
}

/** 8-bit pixel service cluster / node icon */
export function PixelNodeIcon(props: IconProps) {
  return (
    <PixelIcon {...props}>
      <rect x="6" y="1" width="4" height="4" fill="currentColor" />
      <rect x="7" y="5" width="2" height="3" fill="currentColor" opacity="0.65" />
      <rect x="3" y="7" width="10" height="2" fill="currentColor" opacity="0.65" />
      <rect x="1" y="11" width="4" height="4" fill="currentColor" />
      <rect x="6" y="11" width="4" height="4" fill="currentColor" />
      <rect x="11" y="11" width="4" height="4" fill="currentColor" />
      <rect x="2" y="9" width="2" height="2" fill="currentColor" opacity="0.65" />
      <rect x="7" y="9" width="2" height="2" fill="currentColor" opacity="0.65" />
      <rect x="12" y="9" width="2" height="2" fill="currentColor" opacity="0.65" />
    </PixelIcon>
  );
}

/** 8-bit pixel pulse / bar chart icon */
export function PixelChartIcon(props: IconProps) {
  return (
    <PixelIcon {...props}>
      <rect x="1" y="13" width="14" height="2" fill="currentColor" opacity="0.45" />
      <rect x="2" y="8" width="3" height="5" fill="currentColor" />
      <rect x="6" y="5" width="3" height="8" fill="currentColor" />
      <rect x="10" y="2" width="3" height="11" fill="currentColor" />
    </PixelIcon>
  );
}
