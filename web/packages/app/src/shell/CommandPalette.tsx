import { type ThemeChoice, useTheme } from "@codeithax/ui-core/theme.ts";
import { useNavigate } from "@tanstack/react-router";
import {
  Autocomplete,
  Dialog,
  Input,
  Menu,
  MenuItem,
  Modal,
  ModalOverlay,
  SearchField,
  useFilter,
} from "react-aria-components";

type Command = { id: string; label: string; run: () => void };

/** ⌘K palette: every action is a command (design/system/README.md, principle 8). */
export function CommandPalette({ isOpen, onOpenChange }: { isOpen: boolean; onOpenChange: (open: boolean) => void }) {
  const navigate = useNavigate();
  const setTheme = useTheme((s) => s.setChoice);
  const { contains } = useFilter({ sensitivity: "base" });
  const theme = (choice: ThemeChoice, label: string): Command => ({
    id: `theme-${choice}`,
    label,
    run: () => setTheme(choice),
  });
  const commands: Command[] = [
    { id: "go-explorer", label: "Go to Explorer", run: () => navigate({ to: "/explorer" }) },
    { id: "go-overview", label: "Go to Overview", run: () => navigate({ to: "/overview" }) },
    { id: "go-errors", label: "Go to Errors", run: () => navigate({ to: "/errors" }) },
    { id: "go-flows", label: "Go to Flows", run: () => navigate({ to: "/flows" }) },
    { id: "go-impact", label: "Go to Impact", run: () => navigate({ to: "/impact" }) },
    { id: "go-changes", label: "Go to Changes", run: () => navigate({ to: "/changes" }) },
    { id: "go-notes", label: "Go to Notes", run: () => navigate({ to: "/notes" }) },
    { id: "go-bookmarks", label: "Go to Bookmarks", run: () => navigate({ to: "/bookmarks" }) },
    { id: "go-stats", label: "Go to Project stats", run: () => navigate({ to: "/stats" }) },
    { id: "go-index-status", label: "Go to Index status", run: () => navigate({ to: "/index-status" }) },
    { id: "go-jobs", label: "Go to Jobs", run: () => navigate({ to: "/jobs" }) },
    theme("paper", "Use the Paper theme (light)"),
    theme("ink", "Use the Ink theme (dark)"),
    theme("system", "Follow the system theme"),
  ];
  return (
    <ModalOverlay className="cx-scrim" isOpen={isOpen} onOpenChange={onOpenChange} isDismissable>
      <Modal className="cx-palette">
        <Dialog aria-label="Command palette">
          <Autocomplete filter={contains}>
            <SearchField aria-label="Search commands" autoFocus className="cx-palette-input">
              <Input placeholder="Type a command" />
            </SearchField>
            <Menu
              items={commands}
              className="cx-palette-list"
              renderEmptyState={() => <p className="cx-empty">No command matches.</p>}
              onAction={(id) => {
                commands.find((c) => c.id === id)?.run();
                onOpenChange(false);
              }}
            >
              {(c) => (
                <MenuItem id={c.id} className="cx-palette-item">
                  {c.label}
                </MenuItem>
              )}
            </Menu>
          </Autocomplete>
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}
