"use client";

import { useEffect } from "react";

// Tables marked stack-table show each row as a card on a phone, with the column name beside
// each value. The stylesheet reads that name from data-label, which this copies from the
// table's header cells onto every body cell, for rows present now and rows added later.
function labelTable(table: HTMLTableElement) {
	const headers = [...table.querySelectorAll("thead th")].map(
		(header) => header.textContent?.trim() ?? "",
	);
	for (const row of table.querySelectorAll("tbody tr")) {
		[...row.children].forEach((cell, index) => {
			if (!(cell instanceof HTMLTableCellElement)) return;
			const label = cell.colSpan > 1 ? "" : (headers[index] ?? "");
			if (cell.dataset.label !== label) cell.dataset.label = label;
		});
	}
}

export default function TableCardLabels() {
	useEffect(() => {
		let frame = 0;
		const labelAll = () => {
			frame = 0;
			document
				.querySelectorAll<HTMLTableElement>("table.stack-table")
				.forEach(labelTable);
		};
		// One pass per frame however many nodes changed in it.
		const schedule = () => {
			if (!frame) frame = requestAnimationFrame(labelAll);
		};
		schedule();
		const observer = new MutationObserver(schedule);
		observer.observe(document.body, { childList: true, subtree: true });
		return () => {
			observer.disconnect();
			if (frame) cancelAnimationFrame(frame);
		};
	}, []);
	return null;
}
