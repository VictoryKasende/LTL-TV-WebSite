'use client';

import { useEffect } from 'react';
import { trackView } from '../../lib/trackView';

/** Counts the article as read once its page is open (see lib/trackView). */
export default function ArticleViewTracker({ slug }: { slug: string }) {
  useEffect(() => {
    trackView('article', slug);
  }, [slug]);
  return null;
}
