import { Button } from "react-aria-components";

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
