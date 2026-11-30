"use client";

import { useQuery } from "@tanstack/react-query";
import {
	Activity,
	ArrowDownToLine,
	ArrowUpFromLine,
	CheckCircle2,
	Circle,
	Layers,
	Network,
	Server,
} from "lucide-react";
import { api } from "@/lib/api";
import { MeshCoordinate, MeshHealth, MeshHealthMember } from "@/types/mesh";
import {
	CardHeader,
	MESH_QUERY_KEY,
	MESH_STATUS_REFRESH_MS,
	cardClass,
} from "./meshUtils";
import { formatBytes, formatSpeed, relativeTime } from "@/lib/format";

function memberName(member: MeshHealthMember): string {
	return member.name || `Instance ${member.public_key.slice(0, 8)}`;
}

function latencyText(member: MeshHealthMember): string {
	if (member.latency_ms === null) return "not measured";
	const value =
		member.latency_ms < 10
			? member.latency_ms.toFixed(1)
			: Math.round(member.latency_ms).toString();
	return `${value} ms${member.latency_source === "ping" ? ", last ping" : ""}`;
}

interface MapPoint {
	key: string;
	label: string;
	kind: "self" | "member" | "global";
	coordinate: MeshCoordinate;
}

const POINT_CLASSES: Record<MapPoint["kind"], string> = {
	self: "text-primary",
	member: "text-yellow-500",
	global: "text-muted-foreground",
};

// The coordinates of this instance, its members and the connected global nodes on one plane.
// Distance on the plane is estimated latency, so near points answer each other fast.
function LatencyMap({ points }: { points: MapPoint[] }) {
	const xs = points.map((point) => point.coordinate.x);
	const ys = points.map((point) => point.coordinate.y);
	const minX = Math.min(...xs);
	const minY = Math.min(...ys);
	const span = Math.max(1, Math.max(...xs) - minX, Math.max(...ys) - minY);
	const place = (value: number, low: number) =>
		8 + ((value - low) / span) * 84;
	return (
		<div className="space-y-2">
			<svg
				viewBox="0 0 100 100"
				className="w-full h-48"
				role="img"
				aria-label="Latency map from network coordinates"
			>
				{points.map((point) => (
					<g
						key={`${point.kind}-${point.key}`}
						className={POINT_CLASSES[point.kind]}
					>
						<circle
							cx={place(point.coordinate.x, minX)}
							cy={place(point.coordinate.y, minY)}
							r={point.kind === "self" ? 3 : 2}
							fill="currentColor"
						>
							<title>{point.label}</title>
						</circle>
					</g>
				))}
			</svg>
			<div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
				<span className="flex items-center gap-1">
					<Circle className="w-3 h-3 text-primary" />
					This instance
				</span>
				<span className="flex items-center gap-1">
					<Circle className="w-3 h-3 text-yellow-500" />
					Private mesh members
				</span>
				<span className="flex items-center gap-1">
					<Circle className="w-3 h-3 text-muted-foreground" />
					Global nodes connected now
				</span>
				<span>The map spans about {Math.round(span)} ms.</span>
			</div>
		</div>
	);
}

function mapPoints(healthData: MeshHealth): MapPoint[] {
	const points: MapPoint[] = [];
	const own = healthData.coordinates?.self;
	if (own)
		points.push({
			key: "self",
			label: "This instance",
			kind: "self",
			coordinate: own,
		});
	for (const member of healthData.members) {
		if (!member.coordinates) continue;
		points.push({
			key: member.public_key,
			label: `${memberName(member)}${member.estimated_ms !== null ? `, about ${Math.round(member.estimated_ms)} ms` : ""}`,
			kind: "member",
			coordinate: member.coordinates,
		});
	}
	for (const node of healthData.coordinates?.global ?? []) {
		points.push({
			key: node.public_key,
			label: `Global node ${node.public_key.slice(0, 8)}${node.rtt_ms !== null ? `, ${Math.round(node.rtt_ms)} ms measured` : ""}`,
			kind: "global",
			coordinate: node,
		});
	}
	return points;
}

// What this instance gave a member against what it took, in words.
function balanceText(member: MeshHealthMember): string {
	if (member.uploaded === 0 && member.downloaded === 0) return "no transfers";
	if (member.balance > 0)
		return `gave ${formatBytes(member.balance)} more than it took`;
	if (member.balance < 0)
		return `took ${formatBytes(-member.balance)} more than it gave`;
	return "even";
}

// Members online with their latency and upload balance, and the records held per kind. Read only.
export default function MeshHealthCard({
	meshEnabled,
}: {
	meshEnabled: boolean;
}) {
	const { data: healthData } = useQuery({
		queryKey: [...MESH_QUERY_KEY, "health"],
		queryFn: async () => {
			const response = await api.get("/mesh/health");
			return response.data as MeshHealth;
		},
		refetchInterval: MESH_STATUS_REFRESH_MS,
	});

	if (!healthData) return null;
	const members = healthData.members;
	const online = members.filter((member) => member.online).length;
	const slowest = Math.max(
		1,
		...members.map((member) => member.latency_ms ?? 0),
	);
	const totalRecords = healthData.records.reduce(
		(total, entry) => total + entry.records,
		0,
	);
	const points = mapPoints(healthData);

	return (
		<div className={cardClass}>
			<CardHeader
				icon={Activity}
				title="Mesh health"
				status={
					!meshEnabled ? "off" : online > 0 ? "active" : "waiting"
				}
				statusTitle={`${online} of ${members.length} member(s) online`}
				intro="From what the mesh node already measures, so opening this sends nothing to members."
			/>

			{healthData.meshes.length > 0 && (
				<div className="flex flex-wrap items-center gap-2">
					{healthData.meshes.map((mesh) => (
						<span
							key={mesh.id}
							className="px-2 py-0.5 rounded-full text-xs bg-muted text-muted-foreground"
						>
							{mesh.name}, {mesh.connected} of {mesh.members}{" "}
							connected
						</span>
					))}
				</div>
			)}

			<div className="space-y-2">
				<div className="text-sm font-medium">Members</div>
				{members.length === 0 ? (
					<p className="text-sm text-muted-foreground">
						No other member yet.
					</p>
				) : (
					members.map((member) => (
						<div
							key={member.public_key}
							className="flex items-start gap-3 p-3 rounded-lg text-sm bg-muted/50"
						>
							{member.online ? (
								<CheckCircle2 className="w-4 h-4 text-primary flex-shrink-0 mt-0.5" />
							) : (
								<Circle className="w-4 h-4 text-muted-foreground flex-shrink-0 mt-0.5" />
							)}
							<div className="flex-1 min-w-0 space-y-1">
								<div className="flex flex-wrap items-center gap-2">
									<span className="font-medium break-words">
										{memberName(member)}
									</span>
									<span className="text-xs text-muted-foreground">
										{member.meshes.join(", ")}
									</span>
									{member.holds_backups && (
										<span className="px-2 py-0.5 rounded-full text-xs bg-muted text-muted-foreground">
											Holds backups
										</span>
									)}
								</div>
								<div className="text-xs text-muted-foreground">
									{member.connected
										? `Connected since ${relativeTime(member.connected_since)} over ${member.links} link(s)`
										: `Last seen ${relativeTime(member.last_seen_at)}`}
								</div>
								<div className="flex items-center gap-2 text-xs">
									<span className="text-muted-foreground w-24 flex-shrink-0">
										Latency
									</span>
									<div className="flex-1 h-2 rounded-full bg-muted overflow-hidden">
										{member.latency_ms !== null && (
											<div
												className="h-full bg-primary"
												style={{
													width: `${Math.max(
														4,
														(member.latency_ms /
															slowest) *
															100,
													)}%`,
												}}
											/>
										)}
									</div>
									<span className="text-muted-foreground flex-shrink-0">
										{latencyText(member)}
										{member.estimated_ms !== null &&
											`, about ${Math.round(member.estimated_ms)} ms from coordinates`}
									</span>
								</div>
								<div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
									<span className="flex items-center gap-1">
										<ArrowUpFromLine className="w-3 h-3" />
										Uploaded {formatBytes(member.uploaded)}
									</span>
									<span className="flex items-center gap-1">
										<ArrowDownToLine className="w-3 h-3" />
										Downloaded{" "}
										{formatBytes(member.downloaded)}
									</span>
									<span>
										{balanceText(member)} in{" "}
										{healthData.fairness_days} days
									</span>
									{member.probe_bps !== null && (
										<span>
											Link probe{" "}
											{formatSpeed(member.probe_bps)}
										</span>
									)}
								</div>
							</div>
						</div>
					))
				)}
			</div>

			<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
				<div className="p-3 bg-muted/50 rounded-lg space-y-2">
					<div className="flex items-center gap-2 text-sm font-medium">
						<Network className="w-4 h-4 text-muted-foreground" />
						Latency map
					</div>
					{points.length > 1 ? (
						<LatencyMap points={points} />
					) : (
						<div className="text-xs text-muted-foreground">
							Shown once the node has measured ping times. Nearby
							points answer each other fast.
						</div>
					)}
				</div>
				<div className="p-3 bg-muted/50 rounded-lg space-y-2">
					<div className="flex items-center gap-2 text-sm font-medium">
						<Layers className="w-4 h-4 text-muted-foreground" />
						Records held, {totalRecords} in all
					</div>
					{healthData.records.length === 0 ? (
						<div className="text-xs text-muted-foreground">
							No records yet.
						</div>
					) : (
						healthData.records.map((entry) => (
							<div
								key={entry.kind}
								className="flex items-center justify-between gap-2 text-xs"
							>
								<span className="font-mono">{entry.kind}</span>
								<span className="text-muted-foreground">
									{entry.records}, {entry.own} from this
									instance, {formatBytes(entry.bytes)}
								</span>
							</div>
						))
					)}
				</div>
			</div>
			<div className="flex items-center gap-1 text-xs text-muted-foreground">
				<Server className="w-3 h-3" />
				Members the node is connected to now come first, fastest first.
			</div>
		</div>
	);
}
