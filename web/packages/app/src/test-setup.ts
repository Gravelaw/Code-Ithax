// jsdom has no scrolling; the router restores scroll positions on navigation.
window.scrollTo = () => {};
// Nor animations, which react-aria's sliding selection mark asks for: none ever run here.
Element.prototype.getAnimations ??= () => [];

// The Files pane keeps its open rows for the life of the page; each test starts with a new page.
import { resetFilesPane } from "@codeithax/ui-core/views/files/FilesPane.tsx";
import { configure } from "@testing-library/react";
import { afterEach } from "vitest";

// A screen's code is loaded when it is first opened, which takes a busy machine longer than the usual second.
configure({ asyncUtilTimeout: 5000 });

afterEach(() => resetFilesPane());
