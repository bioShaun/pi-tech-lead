export default function (pi) {
  pi.on("session_start", async () => {
    const tools = pi.getActiveTools();
    const hasSubagents = tools.includes("subagent") || tools.includes("subagents_enable");
    const expectPlugin = process.env.BENCH_EXPECT_NATIVE_PLUGIN === "1";
    if (expectPlugin) {
      if (hasSubagents && tools.includes("handoff") && !tools.includes("delegate")) {
        console.error("BENCH_NATIVE_TOOLS_AVAILABLE");
      }
      return;
    }
    if (hasSubagents) {
      console.error("BENCH_NATIVE_TOOLS_AVAILABLE");
    }
  });
}
