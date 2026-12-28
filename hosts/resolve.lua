-- For the console of DaVinci Resolve (Workspace > Console, Lua), with a new, empty 24 fps project open.
-- The free edition can't run script files, so paste the line that resolve_line.py makes from this file.
-- Set PICTURE to a 1920 x 1080 picture and CASES to the rules to run, as in run.py.
-- The effects write the report themselves; see README.md.
local pool = resolve:GetProjectManager():GetCurrentProject():GetMediaPool()
local project = resolve:GetProjectManager():GetCurrentProject()
local ids = {}
for _, e in pairs(resolve:GetEffectsList("video") or {}) do
  local short = type(e) == "table" and e.id:match("OFX Host Tests/Host Test (.+)$")
  if short then ids[short:lower()] = e.id end
end
local media = pool:ImportMedia({ PICTURE })
media = media and media[1]
print("effects found", ids.pattern, "picture", media)
for _, case in ipairs(CASES) do
  local rule, judged = case:match("^(%w+):?(%w*)$")
  if judged == "" then judged = rule end
  local timeline = pool:CreateTimelineFromClips(project:GetTimelineCount() + 1 .. " " .. rule .. " judged as " .. judged, { { mediaPoolItem = media } })
  project:SetCurrentTimeline(timeline)
  local clip = timeline:GetItemListInTrack("video", 1)[1]
  local added = {}
  for _, e in ipairs({ "pattern", rule, "judge " .. judged }) do added[#added + 1] = tostring(clip:AddEffect("ofx", ids[e]) ~= nil) end
  for _, f in ipairs({ 5, 6 }) do
    timeline:SetCurrentTimecode(timeline:GetStartTimecode():sub(1, -3) .. string.format("%02d", f))
    local saved = project:ExportCurrentFrameAsStill(OUT .. "/" .. rule .. "-as-" .. judged .. "." .. f .. ".png")
    bmd.wait(1)
    print(case, "added", table.concat(added, " "), "frame", f, "saved", saved)
  end
end
