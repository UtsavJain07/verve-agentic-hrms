import { Bento } from "@/components/marketing/bento";
import { ClosingCta } from "@/components/marketing/closing-cta";
import { Hero } from "@/components/marketing/hero";
import { Principle } from "@/components/marketing/principle";

/** The landing page. */
export default function LandingPage() {
  return (
    <>
      <Hero />
      <Bento />
      <Principle />
      <ClosingCta />
    </>
  );
}
