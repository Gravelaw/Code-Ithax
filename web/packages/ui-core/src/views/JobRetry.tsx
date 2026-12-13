import { Button } from "react-aria-components";
import { TrustNotice } from "./TrustNotice.tsx";

/** Retry for a job run that failed or was cancelled (`useJobRun`'s `retry`): starts it again with what it
 * was started with. Shown only while the run offers it. */
export function JobRetry({ run }: { run: { retry: (() => void) | undefined; what: string } }) {
  if (!run.retry) return null;
  return (
    <Button className="cx-button" aria-label={`Retry the ${run.what}`} onPress={run.retry}>
      Retry
    </Button>
  );
}

/** A job run's refusal or failure, with Retry: the trust command when the start was refused because the
 * workspace is not trusted (ADR-18), otherwise the error in words. `what` names the action in the notice. */
export function JobProblem({
  run,
  what,
  because,
}: {
  run: { retry: (() => void) | undefined; what: string; error?: string; untrusted?: string };
  what: string;
  because?: string;
}) {
  if (run.untrusted) return <TrustNotice command={run.untrusted} what={what} because={because} />;
  return (
    <>
      {run.error && (
        <p className="cx-empty" role="alert">
          {run.error}
        </p>
      )}
      <JobRetry run={run} />
    </>
  );
}
