"use client";

import { Tv } from "lucide-react";
import TvAppDetails from "@/components/tvApp/TvAppDetails";
import {
	WATCH_PAGE_PADDING,
	WatchPageHeader,
} from "@/components/watch/WatchPageParts";

export default function WatchTvAppPage() {
	return (
		<div style={{ padding: WATCH_PAGE_PADDING }}>
			<WatchPageHeader
				icon={Tv}
				title="TV app"
				description="Kinora for Android TV, Google TV and Fire TV, installed from this server."
			/>
			<TvAppDetails layout="watch" />
		</div>
	);
}
