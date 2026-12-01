-- GCRA (generic cell rate algorithm): takes a hit, or only checks it (peek).
-- KEYS[1]: the key of the limit; it holds one date, in microseconds: when its queue of hits will be empty (the
--          theoretical arrival time, TAT).
-- ARGV: interval, period (microseconds), consume ('1' takes the hit, '0' only checks it).
-- Returns -1 when the hit is allowed, otherwise the date from which it will be.

-- Redis's own clock, shared by every process whatever their clocks say; Redis runs one script at a time, so two hits
-- never read the same date
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])
local period = tonumber(ARGV[2])

-- A queue emptied in the past starts from now: an idle key saves no credit
local tat = math.max(tonumber(redis.call('GET', KEYS[1]) or now), now)
-- A hit adds one interval, and is allowed while the new date stays within now + period
local new_tat = tat + interval
local allowed_at = new_tat - period
if allowed_at > now then
    -- Refused: nothing is written
    return allowed_at
end

if ARGV[3] == '1' then
    -- '%.0f': Lua turns a number into a string with 14 significant digits, and a date in microseconds has 16.
    -- The key expires once its queue is empty.
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return -1
