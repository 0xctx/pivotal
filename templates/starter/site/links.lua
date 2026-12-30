-- pandoc runs this on the README: links and pictures in this repo get their full address, so they work on the page.
local name = os.getenv("PIVOTAL_REPO") or "0xctx/pivotal-starter"
local repo = "https://github.com/" .. name

local function whole(to)
  return to:match("^%a[%w+.-]*:") or to:match("^#") or to:match("^//")
end

function Image(el)
  if whole(el.src) then return nil end
  if el.src:match("^%.%./%.%./") then  -- a page of the repo on GitHub, such as a workflow's badge
    el.src = repo .. "/" .. el.src:sub(7)
  else
    el.src = "https://raw.githubusercontent.com/" .. name .. "/HEAD/" .. el.src:gsub("^%./", "")
  end
  return el
end

function Link(el)
  local to = el.target
  if whole(to) then return nil end
  if to:match("^%.%./%.%./") then
    el.target = repo .. "/" .. to:sub(7)
  else
    el.target = repo .. "/blob/HEAD/" .. to:gsub("^%./", "")
  end
  return el
end
