type LogoMarkProps = {
  size?: number;
  className?: string;
};

/** ReAnchor 标识：上升趋势穿过锚点，下方锚形象征风险约束。 */
export default function LogoMark({ size = 28, className = "" }: LogoMarkProps) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 48 48"
      fill="none"
      aria-hidden="true"
      focusable="false"
      className={className}
    >
      <path
        d="M7 27 16 19 22 23 37 10M30 10H37V17"
        stroke="currentColor"
        strokeWidth="2.6"
        strokeLinecap="square"
        strokeLinejoin="miter"
      />
      <circle
        cx="22"
        cy="23"
        r="4.2"
        fill="hsl(var(--background))"
        stroke="currentColor"
        strokeWidth="2.2"
      />
      <path
        d="M22 27.2V39M12 32C12.8 37.4 16.9 40 22 40C27.1 40 31.2 37.4 32 32M12 32L8 36M32 32L36 36"
        stroke="currentColor"
        strokeWidth="2.2"
        strokeLinecap="square"
        strokeLinejoin="miter"
      />
    </svg>
  );
}
