import { type ErrorComponentProps, Link, useLocation, useRouter } from "@tanstack/react-router";
import { Button } from "react-aria-components";
import { Panes } from "./Panes.tsx";

/** An address with no screen: says so, inside the host's own frame, with the way back in. */
export function NotFound() {
  const { pathname } = useLocation();
  return (
    <Panes title="Page not found">
      <p>
        There is no screen at <span className="cx-mono">{pathname}</span>.
      </p>
      <p>
        <Link to="/explorer">Go to the Explorer</Link>
      </p>
    </Panes>
  );
}

/** What browsers say when a screen's code could not be fetched (Chromium, Firefox, WebKit). */
const NOT_LOADED = /dynamically imported module|importing a module script failed/i;

/** A screen that failed, or whose code could not be loaded (the server stopped, or was updated while the page
 * was open): what went wrong and what to do, with the rest of the app still working around it. */
export function ScreenError({ error, reset }: ErrorComponentProps) {
  const router = useRouter();
  const said = error instanceof Error && error.message ? error.message : String(error);
  // The page keeps a failed load, so only a reload asks for the code again.
  const notLoaded = NOT_LOADED.test(said);
  return (
    <Panes title="This screen could not be shown">
      <p role="alert">
        {notLoaded
          ? "Its code could not be loaded. Code-Ithax was stopped, or updated since you opened this page: check that it is running, then reload."
          : "Something went wrong while drawing it. Nothing you saved is lost."}
      </p>
      <p className="cx-faint cx-mono">{said}</p>
      <div className="cx-tests-actions">
        {!notLoaded && (
          <Button
            className="cx-button cx-primary"
            onPress={() => {
              reset();
              void router.invalidate();
            }}
          >
            Try again
          </Button>
        )}
        <Button className={notLoaded ? "cx-button cx-primary" : "cx-button"} onPress={() => window.location.reload()}>
          Reload the page
        </Button>
      </div>
    </Panes>
  );
}
