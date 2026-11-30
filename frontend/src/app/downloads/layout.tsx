import PageHeader from "@/components/PageHeader";
import DownloadsTabs from "./components/DownloadsTabs";
import { pageWidthClass } from "@/lib/pageLayout";

export default function DownloadsLayout({
	children,
}: {
	children: React.ReactNode;
}) {
	return (
		<div className="min-h-screen">
			<PageHeader
				width="wide"
				title="Downloads"
				description="Live download client monitoring, seeding, and control"
				gradientFrom="blue-600/10"
				gradientVia="cyan-600/10"
				gradientTo="teal-600/10"
			/>
			<div className={`${pageWidthClass("wide")} pt-4`}>
				<DownloadsTabs />
			</div>
			{children}
		</div>
	);
}
