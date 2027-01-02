// Kalmex interface kit for React. Import the settings and parts styles once in the app:
//   import "@kalmex/ui/tokens.css"; import "@kalmex/ui/kit.css";
// then wrap the app in <KalmexProvider> and build every screen from these parts.
export { KalmexProvider, useKalmex } from "./KalmexProvider.jsx";
export { StageBackground } from "./StageBackground.jsx";
export { WindowLayer } from "./WindowLayer.jsx";
export {
  Data, Icon, Button, IconButton, Chip, Dot, Field, Label, Title, Meta, Up, Hint, Note, Text, Lead,
  Page, Section, Stack, Cluster, Actions, Bar, List, Dock, Panel, Window, Menu, MenuItem, MenuFold, Table, TableRow, SectionHead, FormRow, KeyValue, Skeleton, Picture,
  Popover, Choice, Dialog, ProviderMark, SideScroll
} from "./parts.jsx";
export { DayRow, HourRow, ValueLine, SwitchRow, QuietButton, WindowFoot, Guide, GuideStep, GuideCopy, Picks, Pick, Segments, Segment } from "./SmallWindow.jsx";
export { Markdown, SourceNames, WordSpots, inlineMarkdown } from "./Markdown.jsx";
export { ListLink, Document, DocumentLink, HistoryNav } from "./DocumentParts.jsx";
export { Exchange, ExchangeLine, ExchangePart, ExchangeSteps, DocCard } from "./Exchange.jsx";
export { WordList } from "./WordList.jsx";
export { CodeField } from "./CodeField.jsx";
export { DoneLight } from "./DoneLight.jsx";
export { FlowChart } from "./FlowChart.jsx";
export { NumberField } from "./NumberField.jsx";
