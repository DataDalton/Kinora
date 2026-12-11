// Places the panels beside a detail page's poster column. Panels between two full row
// panels form a group, and each group gets as many columns as fit at a readable width but
// never more columns than it has panels. Each panel goes under the shortest column so far,
// which puts one panel in every column before any column takes a second. Until this runs,
// the multi-column rules for .detail-panels in globals.css lay the panels out.

// The narrowest a column gets and the space between panels, in rem. globals.css uses the
// same values for the multi-column fallback.
export const DETAIL_PANEL_MIN_REM = 30;
export const DETAIL_PANEL_GAP_REM = 1.5;

// Set on the container once panels are placed, which switches the CSS to absolute placement.
const ARRANGED_ATTRIBUTE = "data-arranged";

// A full row panel carries fullRowStyle from pageLayout, which sets column-span to all.
function isFullRow(panel: HTMLElement): boolean {
	return panel.style.columnSpan === "all";
}

// The column count for a group of panels at a given container width.
export function groupColumnCount(
	panelCount: number,
	width: number,
	minWidth: number,
	gap: number,
): number {
	const fit = Math.max(1, Math.floor((width + gap) / (minWidth + gap)));
	return Math.max(1, Math.min(fit, panelCount));
}

// The column of each panel when panels of these heights go under the shortest column, the
// leftmost one on a tie.
export function shortestColumnPlacement(
	heights: number[],
	columnCount: number,
	gap: number,
): { columns: number[]; tops: number[]; height: number } {
	const bottoms = new Array<number>(columnCount).fill(0);
	const columns: number[] = [];
	const tops: number[] = [];
	for (const height of heights) {
		let column = 0;
		for (let index = 1; index < columnCount; index++) {
			if (bottoms[index] < bottoms[column]) column = index;
		}
		columns.push(column);
		tops.push(bottoms[column]);
		bottoms[column] += height + gap;
	}
	const tallest = Math.max(0, ...bottoms);
	return { columns, tops, height: heights.length ? tallest - gap : 0 };
}

function arrange(container: HTMLElement): void {
	const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
	const minWidth = DETAIL_PANEL_MIN_REM * rem;
	const gap = DETAIL_PANEL_GAP_REM * rem;
	container.setAttribute(ARRANGED_ATTRIBUTE, "");
	const width = container.clientWidth;
	const panels = Array.from(container.children).filter(
		(child): child is HTMLElement =>
			child instanceof HTMLElement &&
			getComputedStyle(child).display !== "none",
	);

	// Split into groups, with each full row panel as a group of its own.
	const groups: { fullRow: boolean; panels: HTMLElement[] }[] = [];
	for (const panel of panels) {
		const fullRow = isFullRow(panel);
		const last = groups[groups.length - 1];
		if (!fullRow && last && !last.fullRow) last.panels.push(panel);
		else groups.push({ fullRow, panels: [panel] });
	}

	// Widths are set for every group before any height is read, so layout runs once.
	const columnCounts = groups.map((group) =>
		group.fullRow
			? 1
			: groupColumnCount(group.panels.length, width, minWidth, gap),
	);
	groups.forEach((group, index) => {
		const count = columnCounts[index];
		const columnWidth = (width - gap * (count - 1)) / count;
		for (const panel of group.panels) {
			panel.style.setProperty("--panel-width", `${columnWidth}px`);
		}
	});

	let top = 0;
	groups.forEach((group, index) => {
		const count = columnCounts[index];
		const columnWidth = (width - gap * (count - 1)) / count;
		const heights = group.panels.map((panel) => panel.offsetHeight);
		const placement = shortestColumnPlacement(heights, count, gap);
		group.panels.forEach((panel, panelIndex) => {
			const left = placement.columns[panelIndex] * (columnWidth + gap);
			panel.style.setProperty("--panel-left", `${left}px`);
			panel.style.setProperty(
				"--panel-top",
				`${top + placement.tops[panelIndex]}px`,
			);
		});
		top += placement.height + gap;
	});
	container.style.height = `${Math.max(0, top - gap)}px`;
}

// A ref callback for the panels container. It places the panels again when the container
// resizes, a panel changes height, or a panel appears or goes away, and returns the cleanup
// React calls when the container unmounts.
export function arrangeDetailPanels(container: HTMLDivElement | null) {
	if (!container || typeof ResizeObserver === "undefined") return;

	let frame = 0;
	const schedule = () => {
		if (frame) return;
		frame = requestAnimationFrame(() => {
			frame = 0;
			arrange(container);
		});
	};

	const resizeObserver = new ResizeObserver(schedule);
	const observeAll = () => {
		resizeObserver.disconnect();
		resizeObserver.observe(container);
		for (const child of Array.from(container.children)) {
			resizeObserver.observe(child);
		}
	};
	const mutationObserver = new MutationObserver(() => {
		observeAll();
		schedule();
	});

	observeAll();
	mutationObserver.observe(container, { childList: true });
	schedule();

	return () => {
		if (frame) cancelAnimationFrame(frame);
		resizeObserver.disconnect();
		mutationObserver.disconnect();
		container.removeAttribute(ARRANGED_ATTRIBUTE);
		container.style.height = "";
	};
}
