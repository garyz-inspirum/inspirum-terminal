mod backend;
mod theme;
mod types;

pub use backend::settings::BackendSettings;
pub use backend::{
    logical_lines_from_rows, probe_click_selection, probe_drag_selection,
    probe_drag_selection_steps, serialize_windows_program, single_glyph_drag_moved, BackendCommand,
    ClickProbe, DisplayCell, DisplaySnapshot, DragProbeStep, DragSelectionProbe, HistoryCell,
    HistorySnapshot, LogicalLine, MouseButton, MouseModifiers, PtyEvent, SelectionType,
    TerminalBackend, TerminalMode, TerminalSize, SCROLLBACK_LINES,
};
pub use theme::{ColorPalette, RgbColor, TerminalTheme};
pub use types::Size;
