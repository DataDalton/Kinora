"use client";

import type { ReactNode } from "react";
import PageHeader from "@/components/PageHeader";
import PlaybackConversionSettings from "@/components/PlaybackConversionSettings";
import ConversionBenchmarks from "@/components/ConversionBenchmarks";
import RemoteBandwidthSettings from "@/components/RemoteBandwidthSettings";
import NightPrepSettings from "@/components/NightPrepSettings";
import ComputePoolPanel from "@/components/ComputePoolPanel";
import MediaAnalysisSettings from "@/components/MediaAnalysisSettings";
import ClipLengthSetting from "@/components/ClipLengthSetting";
import WatchPartyList from "@/components/party/WatchPartyList";
import TvAppDetails from "@/components/tvApp/TvAppDetails";
import { usePermissions } from "@/contexts/PermissionContext";
import { pageWidthClass } from "@/lib/pageLayout";

// The sections of the Playback group of the settings page. Each uses the full width
// beside the settings sidebar.
function PlaybackSectionFrame({
	title,
	description,
	children,
}: {
	title: string;
	description: string;
	children: ReactNode;
}) {
	return (
		<div>
			<PageHeader
				width="wide"
				title={title}
				description={description}
				gradientFrom="orange-600/10"
				gradientVia="amber-600/10"
				gradientTo="yellow-600/10"
			/>
			<div className={`${pageWidthClass("wide")} py-8`}>{children}</div>
		</div>
	);
}

// Conversions while playing, the benchmarks that set their automatic limit, upload for
// viewers away from home, and prepared copies.
export function StreamingSection() {
	const { hasPermission } = usePermissions();
	return (
		<PlaybackSectionFrame
			title="Streaming"
			description="How many videos convert while playing, upload for viewers away from home, and prepared copies"
		>
			<PlaybackConversionSettings />
			<ConversionBenchmarks canRun={hasPermission("system.settings")} />
			<RemoteBandwidthSettings />
			<NightPrepSettings canEdit={hasPermission("system.admin")} />
		</PlaybackSectionFrame>
	);
}

// The other machines that take conversion and analysis work.
export function ComputePoolSection() {
	const { hasPermission } = usePermissions();
	return (
		<PlaybackSectionFrame
			title="Compute Pool"
			description="Other machines of yours that take conversions and analysis work"
		>
			<ComputePoolPanel canEdit={hasPermission("system.admin")} />
		</PlaybackSectionFrame>
	);
}

// The automatic search for intros, recaps and credits, seek bar thumbnails and music measurements.
export function MediaAnalysisSection() {
	const { hasPermission } = usePermissions();
	return (
		<PlaybackSectionFrame
			title="Media Analysis"
			description="Intros, recaps and credits, seek bar thumbnails and music measurements, found automatically"
		>
			<MediaAnalysisSettings canSave={hasPermission("system.admin")} />
		</PlaybackSectionFrame>
	);
}

// How long a clip viewers cut in the player may be.
export function ClipsSharingSection() {
	return (
		<PlaybackSectionFrame
			title="Clips and Sharing"
			description="Clips viewers cut from a movie or episode in the player"
		>
			<ClipLengthSetting />
		</PlaybackSectionFrame>
	);
}

// Watch parties running on this server.
export function WatchPartiesSection() {
	return (
		<PlaybackSectionFrame
			title="Watch Parties"
			description="Watch together, each on your own screen"
		>
			<WatchPartyList />
		</PlaybackSectionFrame>
	);
}

// The TV app download, its setup steps and the release source.
export function TvAppSection() {
	return (
		<PlaybackSectionFrame
			title="TV App"
			description="Kinora for Android TV, Google TV and Fire TV"
		>
			<TvAppDetails />
		</PlaybackSectionFrame>
	);
}
