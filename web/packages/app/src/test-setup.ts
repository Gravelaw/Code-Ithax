// jsdom has no scrolling; the router restores scroll positions on navigation.
window.scrollTo = () => {};

// The Files pane keeps its open rows for the life of the page; each test starts with a new page.
import { resetFilesPane } from "@codeithax/ui-core/views/files/FilesPane.tsx";
import { afterEach } from "vitest";

afterEach(() => resetFilesPane());
