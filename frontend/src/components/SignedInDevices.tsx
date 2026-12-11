"use client";

import { createElement, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
	Laptop,
	Loader2,
	LogOut,
	MonitorSmartphone,
	Smartphone,
	Tablet,
	Tv,
	type LucideIcon,
} from "lucide-react";
import ConfirmModal from "@/components/ConfirmModal";
import { apiErrorMessage } from "@/lib/apiError";
import { relativeTime } from "@/lib/format";
import {
	listSessions,
	revokeOtherSessions,
	revokeSession,
	SESSIONS_QUERY_KEY,
	type UserSession,
} from "@/lib/api/sessions";

// The icon for a session, from its kind for a TV signed in with a phone, otherwise from
// the device label the backend reads from the browser, such as "iPhone".
function deviceIcon(deviceName: string, kind?: string): LucideIcon {
	if (kind === "tv") return Tv;
	if (deviceName === "iPhone" || deviceName === "Android phone") {
		return Smartphone;
	}
	if (deviceName === "iPad" || deviceName === "Android tablet") {
		return Tablet;
	}
	if (deviceName === "Unknown device") return MonitorSmartphone;
	return Laptop;
}

function DeviceRow({
	session,
	onSignOut,
	isSigningOut,
}: {
	session: UserSession;
	onSignOut: (session: UserSession) => void;
	isSigningOut: boolean;
}) {
	return (
		<li className="flex items-center gap-4 py-3">
			<div className="w-10 h-10 rounded-lg bg-muted flex items-center justify-center shrink-0">
				{createElement(deviceIcon(session.deviceName, session.kind), {
					className: "w-5 h-5 text-muted-foreground",
				})}
			</div>
			<div className="flex-1 min-w-0">
				<div className="flex flex-wrap items-center gap-2">
					<span className="font-medium truncate">
						{session.deviceName}
					</span>
					{session.current && (
						<span className="px-2 py-0.5 rounded-full text-xs font-medium bg-primary/10 text-primary">
							This device
						</span>
					)}
				</div>
				<p className="text-sm text-muted-foreground truncate">
					{session.browser} on {session.os}
					{session.ipAddress ? ` · ${session.ipAddress}` : ""}
				</p>
				<p className="text-xs text-muted-foreground">
					{session.current
						? "Active now"
						: `Last active ${relativeTime(session.lastSeenAt)}`}
				</p>
			</div>
			{!session.current && (
				<button
					type="button"
					onClick={() => onSignOut(session)}
					disabled={isSigningOut}
					title={`Sign out ${session.deviceName}`}
					className="flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg border border-border hover:bg-destructive/10 hover:text-destructive disabled:opacity-50 cursor-pointer transition shrink-0"
				>
					{isSigningOut ? (
						<Loader2 className="w-4 h-4 animate-spin" />
					) : (
						<LogOut className="w-4 h-4" />
					)}
					Sign out
				</button>
			)}
		</li>
	);
}

// The devices signed in to the account, with sign-out for one device or every other device.
export default function SignedInDevices() {
	const queryClient = useQueryClient();
	const [pendingSignOut, setPendingSignOut] = useState<UserSession | null>(
		null,
	);
	const [confirmOthers, setConfirmOthers] = useState(false);
	const [message, setMessage] = useState<{
		type: "success" | "error";
		text: string;
	} | null>(null);

	const {
		data: sessions,
		isLoading,
		isError,
	} = useQuery({
		queryKey: SESSIONS_QUERY_KEY,
		queryFn: listSessions,
	});

	const signOutOne = useMutation({
		mutationFn: (session: UserSession) => revokeSession(session.id),
		onSuccess: (_result, session) => {
			setMessage({
				type: "success",
				text: `Signed out ${session.deviceName}`,
			});
		},
		onError: (err) => {
			setMessage({
				type: "error",
				text: apiErrorMessage(err, "Failed to sign out the device"),
			});
		},
		onSettled: () => {
			queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
		},
	});

	const signOutOthers = useMutation({
		mutationFn: revokeOtherSessions,
		onSuccess: (count) => {
			setMessage({
				type: "success",
				text:
					count === 1
						? "Signed out 1 other device"
						: `Signed out ${count} other devices`,
			});
		},
		onError: (err) => {
			setMessage({
				type: "error",
				text: apiErrorMessage(err, "Failed to sign out other devices"),
			});
		},
		onSettled: () => {
			queryClient.invalidateQueries({ queryKey: SESSIONS_QUERY_KEY });
		},
	});

	const otherCount = (sessions ?? []).filter((s) => !s.current).length;

	return (
		<div className="bg-card border border-border rounded-lg p-6">
			<div className="flex flex-wrap items-center justify-between gap-4 mb-6">
				<h2 className="text-2xl font-bold flex items-center gap-2">
					<MonitorSmartphone className="w-6 h-6" />
					Signed-in Devices
				</h2>
				{otherCount > 0 && (
					<button
						type="button"
						onClick={() => setConfirmOthers(true)}
						disabled={signOutOthers.isPending}
						className="flex items-center gap-1.5 px-3 py-1.5 text-sm rounded-lg border border-border hover:bg-destructive/10 hover:text-destructive disabled:opacity-50 cursor-pointer transition"
					>
						{signOutOthers.isPending ? (
							<Loader2 className="w-4 h-4 animate-spin" />
						) : (
							<LogOut className="w-4 h-4" />
						)}
						Sign out all other devices
					</button>
				)}
			</div>

			{message && (
				<div
					className={`p-4 rounded-lg mb-4 ${
						message.type === "success"
							? "bg-green-500/10 border border-green-500/20 text-green-400"
							: "bg-red-500/10 border border-red-500/20 text-red-400"
					}`}
				>
					{message.text}
				</div>
			)}

			{isLoading ? (
				<div className="text-center py-8 text-muted-foreground">
					Loading...
				</div>
			) : isError ? (
				<div className="text-center py-8 text-muted-foreground">
					Failed to load signed-in devices
				</div>
			) : sessions && sessions.length > 0 ? (
				<ul className="divide-y divide-border">
					{sessions.map((session) => (
						<DeviceRow
							key={session.id}
							session={session}
							onSignOut={setPendingSignOut}
							isSigningOut={
								signOutOne.isPending &&
								signOutOne.variables?.id === session.id
							}
						/>
					))}
				</ul>
			) : (
				<div className="text-center py-8 text-muted-foreground">
					No signed-in devices
				</div>
			)}

			<ConfirmModal
				isOpen={pendingSignOut !== null}
				title="Sign out device"
				message={
					pendingSignOut
						? `${pendingSignOut.deviceName} (${pendingSignOut.browser}) will need to sign in again.`
						: ""
				}
				confirmText="Sign out"
				variant="danger"
				onConfirm={() => {
					if (pendingSignOut) signOutOne.mutate(pendingSignOut);
					setPendingSignOut(null);
				}}
				onCancel={() => setPendingSignOut(null)}
			/>

			<ConfirmModal
				isOpen={confirmOthers}
				title="Sign out all other devices"
				message={`Every device except this one will need to sign in again. ${
					otherCount === 1
						? "1 device will be signed out."
						: `${otherCount} devices will be signed out.`
				}`}
				confirmText="Sign out all"
				variant="danger"
				onConfirm={() => {
					setConfirmOthers(false);
					signOutOthers.mutate();
				}}
				onCancel={() => setConfirmOthers(false)}
			/>
		</div>
	);
}
