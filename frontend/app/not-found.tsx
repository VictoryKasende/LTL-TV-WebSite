import Link from 'next/link';
import type { Metadata } from 'next';
import { ArrowLeft, CalendarDays, Mail, MessageSquareHeart, Newspaper, Radio, Tv } from 'lucide-react';
import Container from '../components/ui/Container';

export const metadata: Metadata = {
  title: 'Page introuvable',
  robots: { index: false, follow: true },
};

const SHORTCUTS = [
  { href: '/emissions', label: 'Émissions', text: 'Tous nos programmes et leurs épisodes', Icon: Tv },
  { href: '/programmes', label: 'Grille TV', text: 'Ce qui passe cette semaine', Icon: CalendarDays },
  { href: '/articles', label: 'Articles', text: 'Enseignements et réflexions', Icon: Newspaper },
  { href: '/temoignages', label: 'Témoignages', text: 'Ce que Dieu fait dans les vies', Icon: MessageSquareHeart },
  { href: '/contact', label: 'Contact', text: 'Écrivez-nous, nous répondons', Icon: Mail },
];

/** Page affichée pour toute adresse qui n'existe pas (ou plus) sur le site. */
export default function NotFound() {
  return (
    <>
      <section className="bg-brand-700 text-white relative overflow-hidden">
        <div
          aria-hidden
          className="absolute inset-0 opacity-70"
          style={{ background: 'radial-gradient(55% 70% at 80% 20%, rgba(61,83,234,0.45), transparent 70%)' }}
        />
        <Container className="relative py-16 md:py-24 grid md:grid-cols-[1fr_auto] items-center gap-10">
          <div>
            <div className="inline-flex items-center gap-2 rounded-full border border-white/20 bg-white/5 px-4 py-1.5 text-xs uppercase tracking-[0.2em] text-brand-200 mb-6">
              <Radio className="h-3 w-3" strokeWidth={2.5} />
              Page introuvable
            </div>
            <h1 className="font-display tracking-tight leading-[0.95] text-[clamp(2.5rem,6vw,4.5rem)] max-w-2xl text-balance">
              Cette page n’est plus à l’antenne.
            </h1>
            <p className="mt-5 max-w-xl text-lg text-white/80 leading-relaxed">
              Le lien est peut-être incomplet, ou la page a été déplacée. Pas d’inquiétude :
              tout le reste de LTL TV est là.
            </p>
            <div className="mt-8 flex flex-wrap gap-3">
              <Link
                href="/"
                className="inline-flex items-center gap-2 rounded-full bg-signal-400 text-brand-800 font-semibold px-6 py-3 hover:bg-signal-500 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-white focus-visible:ring-offset-2 focus-visible:ring-offset-brand-700"
              >
                <ArrowLeft className="h-4 w-4" strokeWidth={2.5} />
                Retour à l’accueil
              </Link>
              <Link
                href="/emissions"
                className="inline-flex items-center gap-2 rounded-full border border-white/40 text-white font-semibold px-6 py-3 hover:bg-white/10 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-white"
              >
                <Tv className="h-4 w-4" strokeWidth={2.5} />
                Voir les émissions
              </Link>
            </div>
          </div>
          <p
            aria-hidden
            className="font-display leading-none text-[clamp(7rem,22vw,15rem)] text-white/10 select-none text-center md:text-right"
          >
            404
          </p>
        </Container>
      </section>

      <section className="bg-paper-100 py-12 md:py-16">
        <Container>
          <h2 className="text-xs uppercase tracking-[0.2em] font-bold text-brand-700 mb-6">Continuer sur LTL TV</h2>
          <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {SHORTCUTS.map(({ href, label, text, Icon }) => (
              <li key={href}>
                <Link
                  href={href}
                  className="group flex h-full flex-col gap-3 rounded-xl border border-paper-300 bg-white p-5 shadow-card transition hover:-translate-y-0.5 hover:border-brand-500 hover:shadow-card-hover focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500"
                >
                  <span className="inline-flex h-10 w-10 items-center justify-center rounded-lg bg-brand-50 text-brand-500">
                    <Icon className="h-5 w-5" strokeWidth={2} />
                  </span>
                  <span className="font-bold text-brand-700 group-hover:text-brand-500">{label}</span>
                  <span className="text-sm text-ink-500 leading-snug">{text}</span>
                </Link>
              </li>
            ))}
          </ul>
        </Container>
      </section>
    </>
  );
}
