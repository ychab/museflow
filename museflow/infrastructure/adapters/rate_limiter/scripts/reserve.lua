-- Takes the next free slot of a limit, now or later: a caller waits for its own slot instead of polling for one.
-- KEYS[1]: the key of the limit (see gcra.lua).
-- ARGV: interval, period, max wait (microseconds).
-- Returns {reserved (1 or 0), the wait until the slot starts (microseconds)}: a wait rather than a date, as the
-- caller sleeps on its own clock, which may differ from Redis's. A slot starting after the max wait is not taken,
-- nothing is written.

local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])
local period = tonumber(ARGV[2])
local max_wait = tonumber(ARGV[3])

-- As a hit (gcra.lua), but the date always moves one interval later: a slot in the future is taken, not refused
local tat = math.max(tonumber(redis.call('GET', KEYS[1]) or now), now)
local new_tat = tat + interval
local wait = math.max(new_tat - period - now, 0)
if wait > max_wait then
    return {0, wait}
end

redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
return {1, wait}
