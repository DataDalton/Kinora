import { render, waitFor } from "@testing-library/react";
import { describe, expect, test } from "vitest";
import TableCardLabels from "@/components/TableCardLabels";

function Table({ rows }: { rows: string[][] }) {
	return (
		<table className="stack-table">
			<thead>
				<tr>
					<th>Name</th>
					<th>Status</th>
					<th></th>
				</tr>
			</thead>
			<tbody>
				{rows.map((row) => (
					<tr key={row[0]}>
						{row.map((cell, index) => (
							<td key={index}>{cell}</td>
						))}
					</tr>
				))}
			</tbody>
		</table>
	);
}

const labels = (container: HTMLElement) =>
	[...container.querySelectorAll("td")].map((cell) => cell.dataset.label);

describe("TableCardLabels", () => {
	test("copies each column name onto the cells under it", async () => {
		const { container } = render(
			<>
				<TableCardLabels />
				<Table rows={[["Movies", "Healthy", "Edit"]]} />
			</>,
		);
		await waitFor(() =>
			expect(labels(container)).toEqual(["Name", "Status", ""]),
		);
	});

	test("labels rows added after the first pass", async () => {
		const { container, rerender } = render(
			<>
				<TableCardLabels />
				<Table rows={[["Movies", "Healthy", "Edit"]]} />
			</>,
		);
		await waitFor(() => expect(labels(container)).toHaveLength(3));
		rerender(
			<>
				<TableCardLabels />
				<Table
					rows={[
						["Movies", "Healthy", "Edit"],
						["Shows", "Warning", "Edit"],
					]}
				/>
			</>,
		);
		await waitFor(() =>
			expect(labels(container)).toEqual([
				"Name",
				"Status",
				"",
				"Name",
				"Status",
				"",
			]),
		);
	});

	test("leaves a cell that spans the row without a label", async () => {
		const { container } = render(
			<>
				<TableCardLabels />
				<table className="stack-table">
					<thead>
						<tr>
							<th>Name</th>
							<th>Status</th>
						</tr>
					</thead>
					<tbody>
						<tr>
							<td colSpan={2}>Nothing here yet</td>
						</tr>
					</tbody>
				</table>
			</>,
		);
		await waitFor(() => expect(labels(container)).toEqual([""]));
	});

	test("ignores tables that are not marked", async () => {
		const { container } = render(
			<>
				<TableCardLabels />
				<table>
					<thead>
						<tr>
							<th>Name</th>
						</tr>
					</thead>
					<tbody>
						<tr>
							<td>Movies</td>
						</tr>
					</tbody>
				</table>
			</>,
		);
		await new Promise((resolve) => setTimeout(resolve, 50));
		expect(labels(container)).toEqual([undefined]);
	});
});
