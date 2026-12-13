interface IconProps {
  className?: string;
}

function IconBase({ children, className }: IconProps & { children: React.ReactNode }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      className={className}
      aria-hidden="true"
    >
      {children}
    </svg>
  );
}

export function SearchIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <circle cx="9" cy="9" r="5" />
      <path d="M13 13l4 4" />
    </IconBase>
  );
}

export function LocationIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <path d="M10 17s-5-4.5-5-8.5a5 5 0 0110 0c0 4-5 8.5-5 8.5z" />
      <circle cx="10" cy="9" r="2" />
    </IconBase>
  );
}

export function BusIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <path d="M6 17V7a2 2 0 012-2h4a2 2 0 012 2v10" />
      <path d="M6 17h8" />
      <path d="M6 20h2M14 20h2" />
      <path d="M8 9h4" />
    </IconBase>
  );
}

export function SubwayIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <rect x="5" y="3.5" width="10" height="11" rx="2" />
      <path d="M7.5 7h5" />
      <path d="M7.5 11h5" />
      <circle cx="8" cy="13" r="0.8" fill="currentColor" stroke="none" />
      <circle cx="12" cy="13" r="0.8" fill="currentColor" stroke="none" />
      <path d="M7 17l2-2.5M13 17l-2-2.5" />
    </IconBase>
  );
}

export function CarIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <path d="M3 14v-3l2-3h10l2 3v3" />
      <path d="M3 14h14" />
      <circle cx="6.5" cy="16" r="1.5" />
      <circle cx="15.5" cy="16" r="1.5" />
      <path d="M6 11h8" />
    </IconBase>
  );
}

export function RouteIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <circle cx="5" cy="15" r="2" />
      <circle cx="15" cy="5" r="2" />
      <path d="M7 14c2-1 3-3 5-4s2-2 4-3" />
    </IconBase>
  );
}

export function InfoIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <circle cx="10" cy="10" r="7" />
      <path d="M10 9v5" />
      <circle cx="10" cy="6.5" r="0.8" fill="currentColor" stroke="none" />
    </IconBase>
  );
}

export function ErrorIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <circle cx="10" cy="10" r="7" />
      <path d="M10 6.5v3.5" />
      <circle cx="10" cy="14" r="0.8" fill="currentColor" stroke="none" />
    </IconBase>
  );
}

export function CopyIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <rect x="6" y="3" width="9" height="11" rx="1.5" />
      <path d="M4 7v9a1.5 1.5 0 001.5 1.5h9" />
    </IconBase>
  );
}

export function CheckIcon({ className }: IconProps) {
  return (
    <IconBase className={className}>
      <path d="M4 10l4 4 8-8" />
    </IconBase>
  );
}
