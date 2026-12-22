import React from "react";

/* Editorial illustrations. Measured values are identified in the adjoining text. */
function StudyDrawing({ slug }: { slug: string }) {
  if (slug === "accessible-hardware") return (
    <svg aria-hidden="true" viewBox="0 0 320 130" stroke="currentColor" fill="none" strokeWidth="1.6">
      <g transform="translate(77 65) scale(1 .52) rotate(-45)">
        {[-14, 0, 14].map(offset => <rect key={offset} x={offset} y={offset} width="115" height="65" rx="5" className="r-board-face" />)}
        <rect x="33" y="29" width="76" height="34" rx="2" />
        {Array.from({length: 11}, (_, i) => <path key={i} d={`M${27 + 8 * i} 13V7m0 73v7`} />)}
      </g>
      <path d="M180 42l14-12h43m-71 47 17 18h64" strokeDasharray="3 3" />
      <circle cx="240" cy="30" r="3" /><circle cx="250" cy="95" r="3" />
    </svg>
  );
  if (slug === "same-model-better-harness") return (
    <svg aria-hidden="true" viewBox="0 0 320 130">
      <g stroke="currentColor" fill="none">
        {[70, 110, 150, 190, 230, 270].map(x => <path key={x} d={`M${x} 22v85`} opacity=".18" strokeDasharray="2 4" />)}
        <path className="r-bar" d="M70 35h96v18H70z" fill="currentColor" opacity=".32" />
        <path className="r-bar" d="M70 70h166v18H70z" fill="currentColor" />
      </g>
      <g fill="currentColor" fontSize="13" fontWeight="650" fontFamily="inherit"><text x="174" y="49">48%</text><text x="244" y="84">83%</text></g>
    </svg>
  );
  if (slug === "bonsai-27b-on-8gb") return (
    <svg aria-hidden="true" viewBox="0 0 320 130">
      {[0, 1, 2].map((layer) => <g key={layer} className="r-lift" style={{ ["--i" as string]: layer }}><g transform={`translate(${39 + layer * 65} ${44 - layer * 9}) skewY(10)`}>
        <rect x="9" y="7" width="109" height="60" rx="4" className="r-board-side" stroke="currentColor" />
        <rect width="109" height="60" rx="4" className="r-board-face" stroke="currentColor" />
        <text x="34" y="42" fontSize="28" fontWeight="650" textAnchor="middle" fill="currentColor" fontFamily="inherit">{["−1", "0", "+1"][layer]}</text>
      </g></g>)}
    </svg>
  );
  if (slug === "evidence-based-execution") return (
    <svg aria-hidden="true" viewBox="0 0 320 130" stroke="currentColor" fill="none" strokeWidth="2">
      <path d="M86 23h81l17 17v62H86zM166 23v18h18" className="r-board-face" />
      <path d="M101 50h45m-45 12h65m-65 12h46m-46 12h38" opacity=".6" />
      <circle cx="193" cy="68" r="32" className="r-board-face" /><path d="m215 92 22 23" strokeWidth="5" />
      <path className="r-draw" pathLength="1" d="m180 68 9 9 18-20" strokeWidth="3" />
    </svg>
  );
  return (
    <svg aria-hidden="true" viewBox="0 0 320 130" stroke="currentColor" fill="none" strokeWidth="1.8">
      <path d="M59 65h28q8 0 15-8l14-15q6-7 16-7h31M88 65q7 0 14 8l14 15q6 7 16 7h31m18-60h11q8 0 15 9l9 13q6 8 14 8h19m-68 30h11q8 0 15-9l9-13q6-8 14-8" />
      <rect x="42" y="53" width="24" height="24" rx="4" className="r-board-face" />
      <circle cx="167" cy="35" r="12" className="r-board-face" /><circle cx="167" cy="95" r="12" className="r-board-face" />
      <circle cx="255" cy="65" r="17" className="r-board-face" /><path className="r-draw" pathLength="1" d="m247 65 6 6 10-12" />
    </svg>
  );
}

export function StudyArt({ slug }: { slug: string }) {
  return <div className="r-study-art" aria-hidden="true"><StudyDrawing slug={slug} /></div>;
}
