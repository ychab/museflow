-- GCRA (generic cell rate algorithm): takes a hit in every limit given if they all allow it now, or none.
-- KEYS: the keys of the limits; each holds one date, in microseconds: when its queue of hits will be empty (the
--       theoretical arrival time, TAT).
-- ARGV: interval, period (microseconds) of each key in turn.
-- Returns one value per key, in their order: -1 if its limit allows the hit, otherwise the date from which it will.
--         The hits are taken only when every value is -1.

-- Redis's own clock, shared by every process whatever their clocks say; Redis runs one script at a time, so two hits
-- never read the same date
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])

local new_tats = {}
local allowed_dates = {}
local refused = false
for i, key in ipairs(KEYS) do
    local interval = tonumber(ARGV[2 * i - 1])
    local period = tonumber(ARGV[2 * i])
    -- A queue emptied in the past starts from now: an idle key saves no credit
    local tat = math.max(tonumber(redis.call('GET', key) or now), now)
    -- A hit adds one interval, and is allowed while the new date stays within now + period
    new_tats[i] = tat + interval
    local allowed_at = new_tats[i] - period
    allowed_dates[i] = -1
    if allowed_at > now then
        allowed_dates[i] = allowed_at
        refused = true
    end
end

-- Refused: nothing is written, so a refused attempt holds no room in the limits that had some
if refused then
    return allowed_dates
end

for i, key in ipairs(KEYS) do
    -- '%.0f': Lua turns a number into a string with 14 significant digits, and a date in microseconds has 16.
    -- The key expires once its queue is empty.
    redis.call('SET', key, string.format('%.0f', new_tats[i]), 'PX', math.ceil((new_tats[i] - now) / 1000))
end
return allowed_dates
