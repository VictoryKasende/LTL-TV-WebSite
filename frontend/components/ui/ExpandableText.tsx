'use client';

import { useEffect, useId, useRef, useState } from 'react';

type Props = {
  text: string;
  /** Lignes visibles avant « Lire la suite ». */
  lines?: number;
  className?: string;
  buttonClassName?: string;
};

/**
 * Un texte long coupé après quelques lignes, avec « Lire la suite » / « Réduire ».
 * Le bouton n'apparaît que si le texte dépasse vraiment la limite.
 */
export default function ExpandableText({ text, lines = 4, className = '', buttonClassName = '' }: Props) {
  const ref = useRef<HTMLParagraphElement>(null);
  const id = useId();
  const [expanded, setExpanded] = useState(false);
  const [overflows, setOverflows] = useState(false);

  // Un nouveau texte (autre épisode) repart replié.
  useEffect(() => {
    setExpanded(false);
  }, [text]);

  // Mesure si le texte replié est coupé ; refait la mesure quand la largeur change.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = () => {
      if (expanded) return;
      setOverflows(el.scrollHeight - el.clientHeight > 2);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [text, expanded, lines]);

  const clampStyle = expanded
    ? undefined
    : {
        display: '-webkit-box',
        WebkitLineClamp: lines,
        WebkitBoxOrient: 'vertical' as const,
        overflow: 'hidden',
      };

  return (
    <div>
      <p id={id} ref={ref} className={className} style={clampStyle}>
        {text}
      </p>
      {(overflows || expanded) && (
        <button
          type="button"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
          aria-controls={id}
          className={buttonClassName}
        >
          {expanded ? 'Réduire' : 'Lire la suite'}
        </button>
      )}
    </div>
  );
}
