-- Refuses every hit for a delay a remote service asked for (a Retry-After).
-- KEYS[1]: the key of the limit (see gcra.lua).
-- ARGV: interval, period, delay (microseconds).
-- Returns 0.

local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local interval = tonumber(ARGV[1])
local period = tonumber(ARGV[2])
local delay = tonumber(ARGV[3])

-- Fills the queue up to the brim: the next hit is allowed at now + delay, then one per interval, without a burst
local tat = math.max(tonumber(redis.call('GET', KEYS[1]) or now), now)
local new_tat = now + delay + period - interval
-- Never earlier: a longer wait asked before is kept
if new_tat > tat then
    redis.call('SET', KEYS[1], string.format('%.0f', new_tat), 'PX', math.ceil((new_tat - now) / 1000))
end
return 0
