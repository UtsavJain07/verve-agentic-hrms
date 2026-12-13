import { loadCareerJob, type CareerJobResult } from "@/lib/careers/load";
import type { CareerJobPageView } from "@/lib/careers/types";
import { Markdown } from "@/lib/markdown/render";

import { CareersProblem } from "./careers-problem";
import { JobFacts } from "./job-facts";
import { SandboxNotice } from "./sandbox-notice";

/** The job itself: its title and facts, the sandbox notice, and the description, rendered here on the server. */
function JobArticle({ page }: { page: CareerJobPageView }) {
  const { job } = page;
  return (
    <article aria-labelledby="job-title" className="flex flex-col gap-8" data-testid="career-job">
      <header className="flex flex-col gap-4">
        <p className="eyebrow">{page.company}</p>
        <h1 id="job-title" className="text-3xl text-fg sm:text-4xl">
          {job.title}
        </h1>
        <JobFacts job={job} />
      </header>
      {page.sandbox && <SandboxNotice />}
      <section aria-labelledby="job-about" className="flex flex-col gap-4">
        <h2 id="job-about" className="text-xl text-fg">
          About the job
        </h2>
        <Markdown source={job.descriptionMd} className="max-w-prose" />
      </section>
    </article>
  );
}

/**
 * A job's page as its result says: the job, or why there is none. When there
 * is none, this part is marked `data-unavailable` as the page's `peer`, and
 * the application section after it hides itself with CSS: that section is
 * drawn before the job streams in, and needs no script to follow it.
 */
export function CareerJobContent({ id, result }: { id: string; result: CareerJobResult }) {
  if (result.kind === "open") {
    return <JobArticle page={result.page} />;
  }
  return (
    <div className="peer" data-unavailable="">
      {result.kind === "unavailable" ? (
        <CareersProblem
          headingLevel={1}
          title="This job is not open"
          detail="It may have closed, or the link may be incomplete. The jobs open right now are on the careers page."
        />
      ) : (
        <CareersProblem
          headingLevel={1}
          title="This job cannot be shown right now"
          detail="The careers page could not reach Verve's API. Try again in a moment."
          retryHref={`/careers/${id}`}
        />
      )}
    </div>
  );
}

/**
 * One job, read on the server for each visit and streamed into the page.
 * The route's id is read here, inside the page's Suspense section, so the
 * shell around it is prerendered without it.
 */
export async function CareerJobDetails({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <CareerJobContent id={id} result={await loadCareerJob(id)} />;
}
