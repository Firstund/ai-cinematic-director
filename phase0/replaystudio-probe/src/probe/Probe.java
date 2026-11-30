package probe;

import com.google.gson.*;
import com.replaymod.replaystudio.PacketData;
import com.replaymod.replaystudio.data.Marker;
import com.replaymod.replaystudio.data.ModInfo;
import com.replaymod.replaystudio.io.ReplayInputStream;
import com.replaymod.replaystudio.lib.viaversion.api.protocol.packet.State;
import com.replaymod.replaystudio.lib.viaversion.api.protocol.version.ProtocolVersion;
import com.replaymod.replaystudio.lib.viaversion.protocols.v1_20_5to1_21.packet.ClientboundConfigurationPackets1_21;
import com.replaymod.replaystudio.lib.viaversion.protocols.v1_20_5to1_21.packet.ClientboundPackets1_21;
import com.replaymod.replaystudio.protocol.Packet;
import com.replaymod.replaystudio.protocol.PacketType;
import com.replaymod.replaystudio.protocol.PacketTypeRegistry;
import com.replaymod.replaystudio.protocol.packets.*;
import com.replaymod.replaystudio.protocol.registry.Registries;
import com.replaymod.replaystudio.replay.ReplayMetaData;
import com.replaymod.replaystudio.replay.ZipReplayFile;
import com.replaymod.replaystudio.studio.ReplayStudio;
import com.replaymod.replaystudio.util.DPosition;
import com.replaymod.replaystudio.util.EntityPositionTracker;
import com.replaymod.replaystudio.util.Location;
import org.apache.commons.lang3.tuple.Pair;
import org.apache.commons.lang3.tuple.Triple;

import java.io.*;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.util.*;

/**
 * Phase 0 probe: reads a .mcpr COPY with ReplayStudio and dumps what the cinematic director needs.
 * Typed ReplayStudio readers are used wherever ReplayStudio has one. Packets that ReplayStudio only
 * identifies (no typed reader) are decoded field-by-field following minecraft-data pc/1.21.1 protocol.json.
 * Packet ids/names come from ReplayStudio's PacketTypeRegistry (ViaVersion mappings) and ViaVersion's
 * ClientboundPackets1_21 enum (protocol 767) - nothing is guessed.
 *
 * usage: Probe <copy.mcpr> <outDir> <entities.json> <sounds.json>
 */
public class Probe {
    static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();
    static final Gson PRETTY = new GsonBuilder().disableHtmlEscaping().setPrettyPrinting().create();

    static Map<Integer, String> entityNames = new HashMap<>();
    static Map<Integer, String> soundNames = new HashMap<>();

    static class Ent {
        int id; String uuid; int type; String typeName; long spawnT = -1; long despawnT = -1;
        double x, y, z; float yaw, pitch, headYaw; boolean known;
        JsonArray track = new JsonArray(); // [t, x, y, z, yaw, pitch, headYaw, src]
        Map<String, Integer> counts = new TreeMap<>();
        void inc(String k) { counts.merge(k, 1, Integer::sum); }
        void point(long t, String src) {
            JsonArray a = new JsonArray();
            a.add(new JsonPrimitive(t)); a.add(new JsonPrimitive(r(x))); a.add(new JsonPrimitive(r(y))); a.add(new JsonPrimitive(r(z)));
            a.add(new JsonPrimitive(r(yaw))); a.add(new JsonPrimitive(r(pitch))); a.add(new JsonPrimitive(r(headYaw))); a.add(new JsonPrimitive(src));
            track.add(a);
        }
    }
    static double r(double v) { return Math.round(v * 1000) / 1000.0; }

    public static void main(String[] args) throws Exception {
        File input = new File(args[0]);
        File outDir = new File(args[1]); outDir.mkdirs();
        for (JsonElement e : new JsonParser().parse(new InputStreamReader(new FileInputStream(args[2]), StandardCharsets.UTF_8)).getAsJsonArray())
            entityNames.put(e.getAsJsonObject().get("id").getAsInt(), e.getAsJsonObject().get("name").getAsString());
        for (JsonElement e : new JsonParser().parse(new InputStreamReader(new FileInputStream(args[3]), StandardCharsets.UTF_8)).getAsJsonArray())
            soundNames.put(e.getAsJsonObject().get("id").getAsInt(), e.getAsJsonObject().get("name").getAsString());

        JsonObject summary = new JsonObject();
        JsonArray errors = new JsonArray();
        // Output file != input so ReplayStudio never writes next to/into the input; we never call save().
        File scratchOut = new File(outDir, "scratch-never-saved.mcpr");
        ZipReplayFile replay = new ZipReplayFile(new ReplayStudio(), input, scratchOut);

        ReplayMetaData meta = replay.getMetaData();
        JsonObject m = new JsonObject();
        m.addProperty("singleplayer", meta.isSingleplayer());
        m.addProperty("serverName", meta.getServerName());
        m.addProperty("durationMs", meta.getDuration());
        m.addProperty("dateEpochMs", meta.getDate());
        m.addProperty("mcVersion", meta.getMcVersion());
        m.addProperty("fileFormat", meta.getFileFormat());
        m.addProperty("fileFormatVersion", meta.getFileFormatVersion());
        m.addProperty("rawProtocol", meta.getRawProtocolVersion());
        m.addProperty("viaProtocolVersion", String.valueOf(meta.getProtocolVersion()));
        m.addProperty("generator", meta.getGenerator());
        m.addProperty("selfId", meta.getSelfId());
        m.add("players", GSON.toJsonTree(meta.getPlayers()));
        summary.add("metaData", m);

        Collection<ModInfo> mods = replay.getModInfo();
        summary.addProperty("modCount", mods.size());
        Optional<Set<Marker>> markers = asJava(replay.getMarkers());
        JsonArray mk = new JsonArray();
        if (markers.isPresent()) for (Marker x : markers.get()) {
            JsonObject o = new JsonObject(); o.addProperty("time", x.getTime()); o.addProperty("name", x.getName());
            o.addProperty("x", x.getX()); o.addProperty("y", x.getY()); o.addProperty("z", x.getZ()); mk.add(o);
        }
        summary.add("markers", mk);
        summary.addProperty("hasTimelinesJson", replay.get("timelines.json").isPresent());

        ProtocolVersion pv = meta.getProtocolVersion();
        PacketTypeRegistry reg = PacketTypeRegistry.get(pv, State.LOGIN);
        ReplayInputStream in = replay.getPacketData(reg);
        Field mcRegF = ReplayInputStream.class.getDeclaredField("mcRegistries"); mcRegF.setAccessible(true);

        Map<String, Integer> packetCounts = new TreeMap<>();
        Map<String, Integer> packetCountsAfterT0 = new TreeMap<>();
        Map<String, Integer> configPayloadChannels = new TreeMap<>();
        Map<String, Integer> playPayloadChannels = new TreeMap<>();
        Map<Integer, Ent> ents = new TreeMap<>();
        JsonArray events = new JsonArray();
        JsonArray blockChanges = new JsonArray();
        JsonArray explosions = new JsonArray();
        JsonArray sounds = new JsonArray();
        JsonArray players = new JsonArray();
        JsonArray joins = new JsonArray();
        JsonArray health = new JsonArray();
        Set<String> chunksLoaded = new TreeSet<>();
        int chunkPackets = 0, chunkUnloads = 0, chunkDecodeOk = 0, chunkDecodeFail = 0, blockEntitiesInChunks = 0;
        String chunkDecodeError = null;
        int sectionsForChunks = -1;
        Map<String, Integer> unknownPlay = new TreeMap<>();
        long lastT = 0; int total = 0;
        JsonObject login = new JsonObject();

        PacketData pd;
        while ((pd = in.readPacket()) != null) {
            total++;
            long t = pd.getTime(); lastT = Math.max(lastT, t);
            Packet p = pd.getPacket();
            State st = p.getRegistry().getState();
            PacketType type = p.getType();
            String viaName = viaName(st, p.getId());
            String key = st + " 0x" + String.format("%02x", p.getId()) + " " + viaName + " / RS:" + type;
            packetCounts.merge(key, 1, Integer::sum);
            if (t > 0) packetCountsAfterT0.merge(key, 1, Integer::sum);
            if (type.isUnknown()) unknownPlay.merge(viaName, 1, Integer::sum);
            try {
                switch (type) {
                    case LoginSuccess: {
                        PacketLoginSuccess ls = PacketLoginSuccess.read(p);
                        login.addProperty("uuid", String.valueOf(field(ls, "id")));
                        login.addProperty("name", String.valueOf(field(ls, "name")));
                        break;
                    }
                    case ConfigCustomPayload: configPayloadChannels.merge(PacketCustomPayload.getId(p), 1, Integer::sum); break;
                    case PluginMessage: playPayloadChannels.merge(PacketCustomPayload.getId(p), 1, Integer::sum); break;
                    case JoinGame: {
                        PacketJoinGame jg = PacketJoinGame.read(p, (Registries) mcRegF.get(in));
                        JsonObject o = new JsonObject();
                        o.addProperty("t", t); o.addProperty("entityIdAsRead", jg.entityId);
                        o.addProperty("dimension", jg.dimension);
                        if (jg.dimensionType != null) {
                            o.addProperty("dimensionType", jg.dimensionType.getName());
                            o.addProperty("minY", jg.dimensionType.getMinY()); o.addProperty("height", jg.dimensionType.getHeight());
                            sectionsForChunks = jg.dimensionType.getSections();
                        }
                        o.addProperty("viewDistance", jg.viewDistance); o.addProperty("simulationDistance", jg.simulationDistance);
                        o.addProperty("gameModeRewrittenByReplayStudio", jg.gameMode);
                        joins.add(o); break;
                    }
                    case Respawn: {
                        JsonObject o = new JsonObject(); o.addProperty("t", t); o.addProperty("respawn", true); joins.add(o); break;
                    }
                    case PlayerListEntry: {
                        for (PacketPlayerListEntry e : PacketPlayerListEntry.read(p)) {
                            if (e.getName() == null) continue;
                            JsonObject o = new JsonObject(); o.addProperty("t", t); o.addProperty("uuid", String.valueOf(e.getUuid()));
                            o.addProperty("name", e.getName()); o.addProperty("gamemode", e.getGamemode()); players.add(o);
                        }
                        break;
                    }
                    case SpawnObject: case SpawnPlayer: case SpawnMob: case SpawnExpOrb: case SpawnPainting: {
                        Ent e = new Ent();
                        try (Packet.Reader r = p.reader()) { // field order: minecraft-data 1.21.1 packet_spawn_entity
                            e.id = r.readVarInt();
                            if (type != PacketType.SpawnExpOrb) { e.uuid = r.readUUID().toString(); e.type = r.readVarInt(); }
                            else { e.type = -2; }
                        }
                        e.typeName = type == PacketType.SpawnExpOrb ? "experience_orb" : entityNames.getOrDefault(e.type, "UNKNOWN(modded?) #" + e.type);
                        Location loc = SpawnEntity.getLocation(p);
                        e.x = loc.getX(); e.y = loc.getY(); e.z = loc.getZ(); e.yaw = loc.getYaw(); e.pitch = loc.getPitch(); e.headYaw = e.yaw;
                        e.spawnT = t; e.known = true;
                        Ent old = ents.get(e.id); if (old != null) { e.track = old.track; e.counts = old.counts; if (old.known) e.inc("respawned_same_id"); }
                        ents.put(e.id, e); e.point(t, "spawn"); break;
                    }
                    case DestroyEntities: {
                        for (int id : PacketDestroyEntities.getEntityIds(p)) { Ent e = ents.get(id); if (e != null) { e.despawnT = t; e.inc("destroy"); } }
                        break;
                    }
                    case EntityPosition: case EntityRotation: case EntityPositionRotation: {
                        int id = EntityId.getEntityId(p); Ent e = ent(ents, id);
                        Triple<DPosition, Pair<Float, Float>, Boolean> mv = PacketEntityMovement.getMovement(p);
                        if (mv.getLeft() != null) { e.x += mv.getLeft().getX(); e.y += mv.getLeft().getY(); e.z += mv.getLeft().getZ(); }
                        if (mv.getMiddle() != null) { e.yaw = mv.getMiddle().getLeft(); e.pitch = mv.getMiddle().getRight(); }
                        e.inc(type.name()); e.point(t, type.name()); break;
                    }
                    case EntityTeleport: {
                        int id = EntityId.getEntityId(p); Ent e = ent(ents, id);
                        Location loc = PacketEntityTeleport.getLocation(p);
                        e.x = loc.getX(); e.y = loc.getY(); e.z = loc.getZ(); e.yaw = loc.getYaw(); e.pitch = loc.getPitch();
                        e.inc("EntityTeleport"); e.point(t, "teleport"); break;
                    }
                    case EntityHeadLook: {
                        int id = EntityId.getEntityId(p); Ent e = ent(ents, id);
                        e.headYaw = PacketEntityHeadLook.getYaw(p); e.inc("EntityHeadLook"); e.point(t, "headlook"); break;
                    }
                    case EntityVelocity: case EntityMetadata: case EntityEquipment: case EntityEffect: case EntityRemoveEffect:
                    case EntityProperties: case EntityAttach: case SetPassengers: {
                        Integer id = EntityId.getEntityId(p); if (id != null) ent(ents, id).inc(type.name()); break;
                    }
                    case EntityAnimation: { // minecraft-data: packet_animation {entityId varint, animation u8}
                        try (Packet.Reader r = p.reader()) { int id = r.readVarInt(); int a = r.readUnsignedByte();
                            ent(ents, id).inc("animation_" + a); events.add(ev(t, "animation", id, "animation", a)); }
                        break;
                    }
                    case EntityStatus: { // packet_entity_status {entityId i32, entityStatus i8}
                        try (Packet.Reader r = p.reader()) { int id = r.readInt(); int s = r.readByte();
                            ent(ents, id).inc("status_" + s); events.add(ev(t, "entity_status", id, "status", s)); }
                        break;
                    }
                    case EntityCollectItem: { // packet_collect
                        try (Packet.Reader r = p.reader()) { int c = r.readVarInt(); int by = r.readVarInt();
                            JsonObject o = ev(t, "collect_item", by, "collected", c); events.add(o); }
                        break;
                    }
                    case CombatEntityDead: { try (Packet.Reader r = p.reader()) { int id = r.readVarInt(); events.add(ev(t, "player_death", id, null, 0)); } break; }
                    case CombatEnter: case CombatEnd: events.add(ev(t, type.name(), -1, null, 0)); break;
                    case UpdateHealth: { // packet_update_health {health f32, food varint, sat f32}
                        try (Packet.Reader r = p.reader()) { JsonArray a = new JsonArray(); a.add(new JsonPrimitive(t));
                            a.add(new JsonPrimitive(r.readFloat())); a.add(new JsonPrimitive(r.readVarInt())); health.add(a); }
                        break;
                    }
                    case BlockChange: case MultiBlockChange: {
                        for (PacketBlockChange bc : PacketBlockChange.readSingleOrBulk(p)) {
                            JsonArray a = new JsonArray(); a.add(new JsonPrimitive(t)); a.add(new JsonPrimitive(bc.getPosition().getX()));
                            a.add(new JsonPrimitive(bc.getPosition().getY())); a.add(new JsonPrimitive(bc.getPosition().getZ()));
                            a.add(new JsonPrimitive(bc.getId())); a.add(new JsonPrimitive(type == PacketType.BlockChange ? "single" : "multi"));
                            blockChanges.add(a);
                        }
                        break;
                    }
                    case Explosion: { // packet_explosion {x,y,z f64, radius f32, affectedBlockOffsets[]...}
                        try (Packet.Reader r = p.reader()) { JsonObject o = new JsonObject(); o.addProperty("t", t);
                            o.addProperty("x", r.readDouble()); o.addProperty("y", r.readDouble()); o.addProperty("z", r.readDouble());
                            o.addProperty("radius", r.readFloat()); o.addProperty("affectedBlocks", r.readVarInt()); explosions.add(o); }
                        break;
                    }
                    case PlaySound: case EntitySoundEffect: { // sound_effect / entity_sound_effect (ItemSoundHolder, soundSource, ...)
                        try (Packet.Reader r = p.reader()) {
                            JsonObject o = new JsonObject(); o.addProperty("t", t); o.addProperty("kind", type == PacketType.PlaySound ? "positional" : "entity");
                            int holder = r.readVarInt();
                            if (holder == 0) { o.addProperty("sound", r.readString()); if (r.readBoolean()) r.readFloat(); }
                            else { o.addProperty("soundRegistryIndex", holder - 1); o.addProperty("sound_vanillaTableGuess", soundNames.getOrDefault(holder, "?")); }
                            o.addProperty("category", r.readVarInt());
                            if (type == PacketType.PlaySound) { o.addProperty("x", r.readInt() / 8.0); o.addProperty("y", r.readInt() / 8.0); o.addProperty("z", r.readInt() / 8.0); }
                            else o.addProperty("entityId", r.readVarInt());
                            o.addProperty("volume", r.readFloat()); o.addProperty("pitch", r.readFloat());
                            sounds.add(o);
                        }
                        break;
                    }
                    case ChunkData: {
                        chunkPackets++;
                        try (Packet.Reader r = p.reader()) { int cx = r.readInt(); int cz = r.readInt(); chunksLoaded.add(cx + "," + cz); }
                        if (sectionsForChunks > 0) {
                            try { PacketChunkData c = PacketChunkData.read(p, sectionsForChunks); chunkDecodeOk++;
                                if (c.getColumn() != null && c.getColumn().tileEntities != null) blockEntitiesInChunks += c.getColumn().tileEntities.length; }
                            catch (Exception ex) { chunkDecodeFail++; if (chunkDecodeError == null) chunkDecodeError = ex.toString(); }
                        }
                        break;
                    }
                    case UnloadChunk: chunkUnloads++; break;
                    case UnknownPlay: {
                        // Not in ReplayStudio's (intentionally non-exhaustive) PacketType enum. Decode only what we need,
                        // per minecraft-data 1.21.1 protocol.json, identified via ViaVersion's ClientboundPackets1_21.
                        if ("HURT_ANIMATION".equals(viaName)) { try (Packet.Reader r = p.reader()) { int id = r.readVarInt(); float yaw = r.readFloat();
                            ent(ents, id).inc("hurt_animation"); JsonObject o = ev(t, "hurt_animation", id, null, 0); o.addProperty("yaw", yaw); events.add(o); } }
                        else if ("DAMAGE_EVENT".equals(viaName)) { try (Packet.Reader r = p.reader()) { int id = r.readVarInt();
                            JsonObject o = ev(t, "damage_event", id, "sourceTypeId", r.readVarInt());
                            o.addProperty("sourceCauseEntity", r.readVarInt() - 1); o.addProperty("sourceDirectEntity", r.readVarInt() - 1);
                            ent(ents, id).inc("damage_event"); events.add(o); } }
                        else if ("LEVEL_EVENT".equals(viaName)) { try (Packet.Reader r = p.reader()) { int eid = r.readInt();
                            com.replaymod.replaystudio.util.IPosition pos = r.readPosition(); JsonObject o = ev(t, "world_event", -1, "effectId", eid);
                            o.addProperty("x", pos.getX()); o.addProperty("y", pos.getY()); o.addProperty("z", pos.getZ()); o.addProperty("data", r.readInt()); events.add(o); } }
                        break;
                    }
                    default: break;
                }
            } catch (Exception ex) {
                if (errors.size() < 50) { JsonObject o = new JsonObject(); o.addProperty("t", t); o.addProperty("packet", key); o.addProperty("error", ex.toString()); errors.add(o); }
            }
            p.release();
        }
        in.close();

        // Cross-check with ReplayStudio's own EntityPositionTracker (what ReplayMod uses for entity-follow previews)
        JsonObject tracker = new JsonObject();
        try {
            EntityPositionTracker tr = new EntityPositionTracker(replay);
            tr.load(x -> {});
            int pid = 157;
            JsonArray s = new JsonArray();
            for (long tt = 0; tt <= meta.getDuration(); tt += 1000) {
                Location l = tr.getEntityPositionAtTimestamp(pid, tt);
                JsonArray a = new JsonArray(); a.add(new JsonPrimitive(tt));
                if (l != null) { a.add(new JsonPrimitive(r(l.getX()))); a.add(new JsonPrimitive(r(l.getY()))); a.add(new JsonPrimitive(r(l.getZ()))); a.add(new JsonPrimitive(r(l.getYaw()))); }
                s.add(a);
            }
            tracker.addProperty("entity", pid); tracker.add("samplesEvery1s", s); tracker.addProperty("ok", true);
        } catch (Exception ex) { tracker.addProperty("ok", false); tracker.addProperty("error", ex.toString()); }
        replay.close();

        // summaries
        summary.add("loginSuccess", login);
        summary.add("joinGame", joins);
        summary.add("playerInfo", players);
        summary.addProperty("totalPacketsAfterReplayStudio", total);
        summary.addProperty("lastPacketTimeMs", lastT);
        summary.add("packetCounts", GSON.toJsonTree(packetCounts));
        summary.add("packetCountsWithTimeAbove0", GSON.toJsonTree(packetCountsAfterT0));
        summary.add("unknownToReplayStudio", GSON.toJsonTree(unknownPlay));
        summary.add("configCustomPayloadChannels", GSON.toJsonTree(configPayloadChannels));
        summary.add("playCustomPayloadChannels", GSON.toJsonTree(playPayloadChannels));
        Map<String, Integer> typeCounts = new TreeMap<>();
        JsonArray entList = new JsonArray();
        JsonObject tracks = new JsonObject();
        for (Ent e : ents.values()) {
            String tn = e.known ? e.typeName : "NO_SPAWN_SEEN";
            typeCounts.merge(tn, 1, Integer::sum);
            JsonObject o = new JsonObject(); o.addProperty("id", e.id); o.addProperty("type", e.type); o.addProperty("typeName", tn);
            o.addProperty("uuid", e.uuid); o.addProperty("spawnT", e.spawnT); o.addProperty("despawnT", e.despawnT);
            o.addProperty("trackPoints", e.track.size()); o.add("counts", GSON.toJsonTree(e.counts));
            entList.add(o);
            tracks.add(String.valueOf(e.id), e.track);
        }
        summary.addProperty("entityCount", ents.size());
        summary.add("entityTypeCounts", GSON.toJsonTree(typeCounts));
        JsonObject ev = new JsonObject();
        Map<String, Integer> evCounts = new TreeMap<>();
        for (JsonElement x : events) evCounts.merge(x.getAsJsonObject().get("kind").getAsString(), 1, Integer::sum);
        ev.add("eventCounts", GSON.toJsonTree(evCounts));
        summary.add("events", ev);
        summary.addProperty("blockChangeCount", blockChanges.size());
        summary.addProperty("explosionCount", explosions.size());
        summary.addProperty("soundCount", sounds.size());
        Map<String, Integer> sndCounts = new TreeMap<>();
        for (JsonElement x : sounds) { JsonObject o = x.getAsJsonObject();
            sndCounts.merge(o.has("sound") ? o.get("sound").getAsString() : ("#" + o.get("soundRegistryIndex").getAsInt() + " " + o.get("sound_vanillaTableGuess").getAsString()), 1, Integer::sum); }
        summary.add("soundCounts", GSON.toJsonTree(sndCounts));
        summary.addProperty("healthUpdates", health.size());
        JsonObject ch = new JsonObject();
        ch.addProperty("chunkDataPackets", chunkPackets); ch.addProperty("distinctChunks", chunksLoaded.size()); ch.addProperty("unloads", chunkUnloads);
        ch.addProperty("sectionsUsed", sectionsForChunks); ch.addProperty("fullDecodeOk", chunkDecodeOk); ch.addProperty("fullDecodeFail", chunkDecodeFail);
        ch.addProperty("firstDecodeError", chunkDecodeError); ch.addProperty("blockEntitiesInDecodedChunks", blockEntitiesInChunks);
        summary.add("chunks", ch);
        summary.add("entityPositionTracker", tracker);
        summary.add("errors", errors);

        write(new File(outDir, "summary.json"), PRETTY.toJson(summary));
        write(new File(outDir, "entities.json"), PRETTY.toJson(entList));
        write(new File(outDir, "tracks.json"), GSON.toJson(tracks));
        JsonObject evOut = new JsonObject(); evOut.add("events", events); evOut.add("sounds", sounds); evOut.add("explosions", explosions);
        evOut.add("blockChanges", blockChanges); evOut.add("health", health);
        write(new File(outDir, "events.json"), GSON.toJson(evOut));
        System.out.println(PRETTY.toJson(summary));
    }

    static Ent ent(Map<Integer, Ent> ents, int id) { return ents.computeIfAbsent(id, k -> { Ent e = new Ent(); e.id = k; return e; }); }
    static JsonObject ev(long t, String kind, int id, String k, int v) {
        JsonObject o = new JsonObject(); o.addProperty("t", t); o.addProperty("kind", kind); o.addProperty("entityId", id); if (k != null) o.addProperty(k, v); return o;
    }
    static String viaName(State st, int id) {
        try {
            if (st == State.PLAY) return ClientboundPackets1_21.values()[id].name();
            if (st == State.CONFIGURATION) return ClientboundConfigurationPackets1_21.values()[id].name();
        } catch (Exception ignored) {}
        return st.name() + "#" + id;
    }
    static Object field(Object o, String n) throws Exception { Field f = o.getClass().getDeclaredField(n); f.setAccessible(true); return f.get(o); }
    static <T> Optional<T> asJava(com.replaymod.replaystudio.lib.guava.base.Optional<T> g) { return g.isPresent() ? Optional.of(g.get()) : Optional.empty(); }
    static void write(File f, String s) throws IOException { try (Writer w = new OutputStreamWriter(new FileOutputStream(f), StandardCharsets.UTF_8)) { w.write(s); } }
}
