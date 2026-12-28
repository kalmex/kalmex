// Kalmex interface kit for React. Import the settings and parts styles once in the app:
//   import "@kalmex/ui/tokens.css"; import "@kalmex/ui/kit.css";
// then wrap the app in <KalmexProvider> and build every screen from these parts.
export { KalmexProvider, useKalmex, useKalmexT } from "./KalmexProvider.jsx";
export { StageBackground } from "./StageBackground.jsx";
export { Deck } from "./Deck.jsx";
export { SavedGrid, SavedCardBody, DeckPage, WindowLayer } from "./SavedGrid.jsx";
export {
  Data, Icon, Button, IconButton, Select, Chip, Dot, Field, Label, Title, Display, Num, Row, Meta, Up, Push, Hint, Note, Text, Lead,
  Page, Section, Stack, Cluster, Actions, Bar, Grid, List, Foot, Dock, Panel, Window, Menu, MenuItem, MenuFold, Table, TableRow, SectionHead, FormRow, KeyValue, Spark, Skeleton, Picture, DeckContext, passProps,
  Popover, Choice, Dialog, placePopover, ProviderMark, ProviderName, SideScroll
} from "./parts.jsx";

export { DayRow, HourRow, ValueLine, SwitchRow, QuietButton, WindowFoot, Guide, GuideStep, GuideCopy, Picks, Pick, Segments, Segment } from "./SmallWindow.jsx";
export { usePreviewState } from "./preview-state.js";

export { Markdown, SourceNames, WordSpots, inlineMarkdown } from './Markdown.jsx'

export { ListLink, Document, DocumentLink, HistoryNav } from './DocumentParts.jsx'

export { Exchange, ExchangeLine, ExchangePart, ExchangeSteps, DocCard } from './Exchange.jsx'
export { WordList } from "./WordList.jsx";
export { CodeField } from "./CodeField.jsx";
export { MultiChoice } from "./MultiChoice.jsx"; export { DoneLight } from "./DoneLight.jsx"; export { FlowChart } from "./FlowChart.jsx"; export { NumberField } from "./NumberField.jsx";
