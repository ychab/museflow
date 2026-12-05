-- GCRA (generic cell rate algorithm): takes a hit in every limit given if they all allow it now, or none.
-- KEYS: the keys of the limits; each holds one date, in microseconds: when its queue of hits will be empty (the
--       theoretical arrival time, TAT).
-- ARGV: interval, period (microseconds) of each key in turn.
-- Returns -1 when the hits are allowed, otherwise the latest date from which a refused one will be.

-- Redis's own clock, shared by every process whatever their clocks say; Redis runs one script at a time, so two hits
-- never read the same date
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])

local new_tats = {}
local retry_at = -1
for i, key in ipairs(KEYS) do
    local interval = tonumber(ARGV[2 * i - 1])
    local period = tonumber(ARGV[2 * i])
    -- A queue emptied in the past starts from now: an idle key saves no credit
    local tat = math.max(tonumber(redis.call('GET', key) or now), now)
    -- A hit adds one interval, and is allowed while the new date stays within now + period
    new_tats[i] = tat + interval
    local allowed_at = new_tats[i] - period
    if allowed_at > now then
        retry_at = math.max(retry_at, allowed_at)
    end
end

-- Refused: nothing is written, so a refused attempt holds no room in the limits that had some
if retry_at >= 0 then
    return retry_at
end

for i, key in ipairs(KEYS) do
    -- '%.0f': Lua turns a number into a string with 14 significant digits, and a date in microseconds has 16.
    -- The key expires once its queue is empty.
    redis.call('SET', key, string.format('%.0f', new_tats[i]), 'PX', math.ceil((new_tats[i] - now) / 1000))
end
return -1
