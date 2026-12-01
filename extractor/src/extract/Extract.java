package extract;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.replaymod.replaystudio.PacketData;
import com.replaymod.replaystudio.io.ReplayInputStream;
import com.replaymod.replaystudio.lib.viaversion.api.protocol.packet.State;
import com.replaymod.replaystudio.lib.viaversion.api.protocol.version.ProtocolVersion;
import com.replaymod.replaystudio.lib.viaversion.protocols.v1_20_5to1_21.packet.ClientboundPackets1_21;
import com.replaymod.replaystudio.protocol.Packet;
import com.replaymod.replaystudio.protocol.PacketType;
import com.replaymod.replaystudio.protocol.PacketTypeRegistry;
import com.replaymod.replaystudio.protocol.packets.EntityId;
import com.replaymod.replaystudio.protocol.packets.PacketBlockChange;
import com.replaymod.replaystudio.protocol.packets.PacketDestroyEntities;
import com.replaymod.replaystudio.protocol.packets.PacketEntityHeadLook;
import com.replaymod.replaystudio.protocol.packets.PacketEntityMovement;
import com.replaymod.replaystudio.protocol.packets.PacketEntityTeleport;
import com.replaymod.replaystudio.protocol.packets.PacketJoinGame;
import com.replaymod.replaystudio.protocol.packets.PacketLoginSuccess;
import com.replaymod.replaystudio.protocol.packets.PacketPlayerListEntry;
import com.replaymod.replaystudio.protocol.packets.PacketPlayerPositionRotation;
import com.replaymod.replaystudio.protocol.registry.Registries;
import com.replaymod.replaystudio.replay.ReplayMetaData;
import com.replaymod.replaystudio.replay.ZipReplayFile;
import com.replaymod.replaystudio.studio.ReplayStudio;
import com.replaymod.replaystudio.util.DPosition;
import com.replaymod.replaystudio.util.Location;
import org.apache.commons.lang3.tuple.Pair;
import org.apache.commons.lang3.tuple.Triple;

import java.io.BufferedWriter;
import java.io.File;
import java.io.FileInputStream;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.io.Writer;
import java.lang.reflect.Field;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Reads a .mcpr copy with ReplayStudio and writes this app's JSON.
 *
 * This is not a ReplayMod file format. Packet fields that ReplayStudio can read
 * use its readers (commit a2e3126). Packets it only identifies are decoded from
 * minecraft-data pc/1.21.1/protocol.json, and only when the replay protocol is
 * 767 (1.21-1.21.1), which Phase 0 read with zero errors.
 *
 * The input file is never saved. ZipReplayFile is given a scratch output inside
 * the destination folder, and save() is never called.
 *
 * Usage:
 *   extract.Extract --input COPY.mcpr --output DIR --entities entities.json --sounds sounds.json
 */
public class Extract {
    static final String FORMAT = "ai-cinematic-director.extraction";
    static final int FORMAT_VERSION = 1;
    static final String EXTRACTOR_VERSION = "1";
    static final String REPLAYSTUDIO_COMMIT = "a2e312635cd305d0dd57218b810c6088b59c18b0";
    static final String MINECRAFT_DATA_COMMIT = "00cce56d0312a2d2d667a1a276e0a445fadc382c";
    static final int PROTOCOL_1_21 = 767;

    static final Gson GSON = new GsonBuilder().disableHtmlEscaping().create();
    static final Gson PRETTY = new GsonBuilder().disableHtmlEscaping().setPrettyPrinting().create();

    static final String T0_NOTE =
            "시각 0(t=0)에 찍힌 패킷은 재생 중 사건이 아닙니다. 녹화 이전 상태가 시작 시각에 몰린 것으로 보이며, 시간 순서로 재생하지 않습니다.";
    static final String T0_UNVERIFIED =
            "이 t=0 묶음이 새로 녹화한 전투 리플레이에도 있는지는 아직 확인하지 않았습니다.";

    public static void main(String[] args) throws Exception {
        Map<String, String> opt = parseArgs(args);
        File input = new File(opt.get("input"));
        File outDir = new File(opt.get("output"));
        if (!input.isFile()) {
            System.err.println("입력 파일이 없습니다: " + input.getPath());
            System.exit(2);
        }
        outDir.mkdirs();

        Map<Integer, String> entityNames = loadIdName(new File(opt.get("entities")));
        Map<Integer, String> soundNames = loadIdName(new File(opt.get("sounds")));
        Integer playerTypeId = null;
        for (Map.Entry<Integer, String> entry : entityNames.entrySet()) {
            if ("player".equals(entry.getValue())) {
                playerTypeId = entry.getKey();
            }
        }

        String sha256 = sha256(input);
        JsonArray errors = new JsonArray();
        File scratch = new File(outDir, "scratch-never-saved.mcpr");
        ZipReplayFile replay = new ZipReplayFile(new ReplayStudio(), input, scratch);
        BufferedWriter tracks = writer(new File(outDir, "tracks.jsonl"));
        BufferedWriter entitiesOut = writer(new File(outDir, "entities.jsonl"));
        BufferedWriter eventsOut = writer(new File(outDir, "events.jsonl"));
        int code = 0;
        try {
            code = run(replay, input, outDir, sha256, entityNames, soundNames, playerTypeId, errors, tracks, entitiesOut, eventsOut);
        } finally {
            tracks.close();
            entitiesOut.close();
            eventsOut.close();
            try {
                replay.close();
            } catch (Exception ignored) {
                // close() only releases the zip. The input is not saved.
            }
            deleteTree(scratch);
            deleteTree(new File(outDir, scratch.getName() + ".cache"));
            deleteTree(new File(outDir, scratch.getName() + ".tmp"));
        }
        if (code != 0) {
            System.exit(code);
        }
    }

    static int run(
            ZipReplayFile replay,
            File input,
            File outDir,
            String sha256,
            Map<Integer, String> entityNames,
            Map<Integer, String> soundNames,
            Integer playerTypeId,
            JsonArray errors,
            BufferedWriter tracks,
            BufferedWriter entitiesOut,
            BufferedWriter eventsOut
    ) throws Exception {
        ReplayMetaData meta = replay.getMetaData();
        boolean decode121 = meta.getRawProtocolVersion() == PROTOCOL_1_21;
        ProtocolVersion pv = meta.getProtocolVersion();
        PacketTypeRegistry registry = PacketTypeRegistry.get(pv, State.LOGIN);
        ReplayInputStream in = replay.getPacketData(registry);
        Field mcRegField = ReplayInputStream.class.getDeclaredField("mcRegistries");
        mcRegField.setAccessible(true);

        Map<Integer, Ent> ents = new HashMap<Integer, Ent>();
        Map<String, PlayerAcc> playersByUuid = new LinkedHashMap<String, PlayerAcc>();
        String recorderUuid = null;
        String recorderName = null;
        Integer recorderEntityId = null;
        Integer viewDistance = null;
        Integer simulationDistance = null;
        String dimension = null;

        long packets = 0;
        long packetsAtT0 = 0;
        long lastT = 0;
        Counts counts = new Counts();
        JsonObject login = new JsonObject();

        PacketData data;
        while ((data = in.readPacket()) != null) {
            packets++;
            long t = data.getTime();
            if (t <= 0) {
                packetsAtT0++;
            }
            if (t > lastT) {
                lastT = t;
            }
            if (packets % 20000L == 0L) {
                progress(packets, t);
            }
            Packet packet = data.getPacket();
            PacketType type = packet.getType();
            String via = null;
            if (type.isUnknown() && decode121 && packet.getRegistry().getState() == State.PLAY) {
                via = viaPlayName(packet.getId());
            }
            try {
                if (type == PacketType.LoginSuccess) {
                    PacketLoginSuccess success = PacketLoginSuccess.read(packet);
                    recorderUuid = String.valueOf(field(success, "id"));
                    recorderName = String.valueOf(field(success, "name"));
                    login.addProperty("uuid", recorderUuid);
                    login.addProperty("name", recorderName);
                    login.addProperty("source", "login_success");
                    touchPlayer(playersByUuid, recorderUuid, recorderName, true);
                } else if (type == PacketType.JoinGame) {
                    PacketJoinGame join = PacketJoinGame.read(packet, (Registries) mcRegField.get(in));
                    if (recorderEntityId == null) {
                        recorderEntityId = join.entityId;
                    }
                    if (join.dimension != null) {
                        dimension = join.dimension;
                    }
                    viewDistance = join.viewDistance;
                    simulationDistance = join.simulationDistance;
                } else if (type == PacketType.PlayerListEntry) {
                    for (PacketPlayerListEntry entry : PacketPlayerListEntry.read(packet)) {
                        if (entry.getUuid() == null || entry.getName() == null) {
                            continue;
                        }
                        String uuid = entry.getUuid().toString();
                        PlayerAcc player = touchPlayer(playersByUuid, uuid, entry.getName(), uuid.equals(recorderUuid));
                        player.gamemodeFromPlayerInfo = entry.getGamemode();
                        player.sawPlayerInfo = true;
                    }
                } else if (type == PacketType.PlayerPositionRotation) {
                    PacketPlayerPositionRotation pos = PacketPlayerPositionRotation.read(packet);
                    if (recorderEntityId != null) {
                        applyRecorderPosition(ents, recorderEntityId, pos, t, tracks, playerTypeId, playersByUuid);
                    }
                } else if (type == PacketType.SpawnObject || type == PacketType.SpawnPlayer || type == PacketType.SpawnMob
                        || type == PacketType.SpawnExpOrb || type == PacketType.SpawnPainting) {
                    readSpawn(packet, type, t, ents, entityNames, playerTypeId, tracks);
                } else if (type == PacketType.DestroyEntities) {
                    for (int id : PacketDestroyEntities.getEntityIds(packet)) {
                        Ent ent = ents.get(id);
                        if (ent != null) {
                            ent.despawnT = t;
                            ent.despawnInitial = t <= 0;
                        }
                    }
                } else if (type == PacketType.EntityPosition || type == PacketType.EntityRotation || type == PacketType.EntityPositionRotation) {
                    int id = EntityId.getEntityId(packet);
                    Ent ent = ent(ents, id);
                    Triple<DPosition, Pair<Float, Float>, Boolean> movement = PacketEntityMovement.getMovement(packet);
                    boolean moved = false;
                    if (movement.getLeft() != null) {
                        ent.x += movement.getLeft().getX();
                        ent.y += movement.getLeft().getY();
                        ent.z += movement.getLeft().getZ();
                        ent.hasPosition = true;
                        moved = true;
                    }
                    if (movement.getMiddle() != null) {
                        ent.yaw = movement.getMiddle().getLeft();
                        ent.pitch = movement.getMiddle().getRight();
                    }
                    if (moved || movement.getMiddle() != null) {
                        // A rotation-only packet still carries yaw/pitch, but the position is the last one we saw.
                        // kind stays "position" only when this packet included a position delta.
                        recordMotion(ent, t, type.name(), moved, tracks, playerTypeId, playersByUuid, recorderEntityId);
                    }
                } else if (type == PacketType.EntityTeleport) {
                    int id = EntityId.getEntityId(packet);
                    Ent ent = ent(ents, id);
                    Location loc = PacketEntityTeleport.getLocation(packet);
                    ent.x = loc.getX();
                    ent.y = loc.getY();
                    ent.z = loc.getZ();
                    ent.yaw = loc.getYaw();
                    ent.pitch = loc.getPitch();
                    ent.hasPosition = true;
                    recordMotion(ent, t, "EntityTeleport", true, tracks, playerTypeId, playersByUuid, recorderEntityId);
                } else if (type == PacketType.EntityHeadLook) {
                    int id = EntityId.getEntityId(packet);
                    Ent ent = ent(ents, id);
                    ent.headYaw = PacketEntityHeadLook.getYaw(packet);
                    recordHead(ent, t, tracks, playerTypeId, playersByUuid, recorderEntityId);
                } else if (decode121 && type == PacketType.EntityAnimation) {
                    try (Packet.Reader reader = packet.reader()) {
                        int id = reader.readVarInt();
                        int animation = reader.readUnsignedByte();
                        writeEvent(eventsOut, counts, t, "animation", eventAnimation(t, id, animation));
                    }
                } else if (decode121 && type == PacketType.UpdateHealth) {
                    try (Packet.Reader reader = packet.reader()) {
                        JsonObject event = baseEvent(t, "health");
                        event.addProperty("health", reader.readFloat());
                        event.addProperty("food", reader.readVarInt());
                        event.addProperty("saturation", reader.readFloat());
                        event.addProperty("subject", "recorder");
                        event.addProperty("source", "set_health");
                        writeEvent(eventsOut, counts, t, "health", event);
                    }
                } else if (decode121 && type == PacketType.CombatEntityDead) {
                    try (Packet.Reader reader = packet.reader()) {
                        JsonObject event = baseEvent(t, "death");
                        event.addProperty("playerId", reader.readVarInt());
                        event.addProperty("source", "player_combat_kill");
                        event.addProperty("deathMessage", "not_decoded");
                        writeEvent(eventsOut, counts, t, "death", event);
                    }
                } else if (decode121 && (type == PacketType.CombatEnter || type == PacketType.CombatEnd)) {
                    JsonObject event = baseEvent(t, "combat");
                    event.addProperty("source", type.name());
                    writeEvent(eventsOut, counts, t, "combat", event);
                } else if (type == PacketType.BlockChange || type == PacketType.MultiBlockChange) {
                    String kind = type == PacketType.BlockChange ? "single" : "multi";
                    for (PacketBlockChange change : PacketBlockChange.readSingleOrBulk(packet)) {
                        JsonObject event = baseEvent(t, "block_change");
                        event.addProperty("x", change.getPosition().getX());
                        event.addProperty("y", change.getPosition().getY());
                        event.addProperty("z", change.getPosition().getZ());
                        event.addProperty("blockStateId", change.getId());
                        event.addProperty("packet", kind);
                        event.addProperty("blockName", "not_decoded");
                        writeEvent(eventsOut, counts, t, "blockChange", event);
                    }
                } else if (decode121 && (type == PacketType.PlaySound || type == PacketType.EntitySoundEffect)) {
                    JsonObject event = readSound(packet, type, t, soundNames);
                    writeEvent(eventsOut, counts, t, "sound", event);
                } else if (decode121 && type.isUnknown() && via != null) {
                    if ("HURT_ANIMATION".equals(via)) {
                        try (Packet.Reader reader = packet.reader()) {
                            JsonObject event = baseEvent(t, "hurt_animation");
                            event.addProperty("entityId", reader.readVarInt());
                            event.addProperty("yaw", reader.readFloat());
                            event.addProperty("source", "hurt_animation");
                            writeEvent(eventsOut, counts, t, "hurtAnimation", event);
                        }
                    } else if ("DAMAGE_EVENT".equals(via)) {
                        try (Packet.Reader reader = packet.reader()) {
                            JsonObject event = baseEvent(t, "damage_event");
                            event.addProperty("entityId", reader.readVarInt());
                            event.addProperty("sourceTypeId", reader.readVarInt());
                            int cause = reader.readVarInt();
                            int direct = reader.readVarInt();
                            event.addProperty("sourceCauseId", cause);
                            event.addProperty("sourceDirectId", direct);
                            // minecraft-data leaves these as raw varints. The protocol's
                            // optional-entity pattern is 0 = absent, otherwise id + 1.
                            event.addProperty("sourceCauseEntityId", cause - 1);
                            event.addProperty("sourceDirectEntityId", direct - 1);
                            event.addProperty("optionalEntityEncoding", "zero_means_absent_else_id_plus_one");
                            writeEvent(eventsOut, counts, t, "damageEvent", event);
                        }
                    }
                }
            } catch (Exception ex) {
                if (errors.size() < 40) {
                    JsonObject error = new JsonObject();
                    error.addProperty("t", t);
                    error.addProperty("packet", String.valueOf(type));
                    error.addProperty("error", ex.toString());
                    errors.add(error);
                }
            }
            packet.release();
        }
        in.close();
        progress(packets, lastT);

        if (recorderUuid != null) {
            touchPlayer(playersByUuid, recorderUuid, recorderName, true);
        }
        linkSpawnedPlayers(ents, playersByUuid, playerTypeId, recorderUuid, recorderEntityId);

        JsonArray playerJson = new JsonArray();
        int unnamedModded = 0;
        for (Ent ent : ents.values()) {
            String typeName = null;
            String typeNameSource = "no_spawn";
            if (ent.spawned) {
                if (ent.experienceOrb) {
                    typeName = "experience_orb";
                    typeNameSource = "spawn_experience_orb_packet";
                } else if (ent.type >= 0 && entityNames.containsKey(ent.type)) {
                    typeName = entityNames.get(ent.type);
                    typeNameSource = "minecraft-data";
                } else if (ent.type >= 0) {
                    typeNameSource = "unnamed";
                    unnamedModded++;
                }
            }
            JsonObject row = new JsonObject();
            row.addProperty("id", ent.id);
            if (ent.uuid != null) {
                row.addProperty("uuid", ent.uuid);
            } else {
                row.add("uuid", JsonNull.INSTANCE);
            }
            if (ent.spawned && !ent.experienceOrb) {
                row.addProperty("type", ent.type);
            } else {
                row.add("type", JsonNull.INSTANCE);
            }
            if (typeName != null) {
                row.addProperty("typeName", typeName);
            } else {
                row.add("typeName", JsonNull.INSTANCE);
            }
            row.addProperty("typeNameSource", typeNameSource);
            row.addProperty("spawned", ent.spawned);
            if (ent.spawned) {
                row.addProperty("spawnT", ent.spawnT);
                row.addProperty("spawnIsInitialState", ent.spawnT <= 0);
            }
            if (ent.despawnT >= 0) {
                row.addProperty("despawnT", ent.despawnT);
                row.addProperty("despawnIsInitialState", ent.despawnInitial);
            } else {
                row.add("despawnT", JsonNull.INSTANCE);
            }
            row.addProperty("initialPositionCount", ent.initialPositionCount);
            row.addProperty("gameplayPositionCount", ent.gameplayPositionCount);
            row.addProperty("initialHeadCount", ent.initialHeadCount);
            row.addProperty("gameplayHeadCount", ent.gameplayHeadCount);
            if (ent.lastInitialPosition != null) {
                row.add("lastInitialPosition", ent.lastInitialPosition);
            }
            entitiesOut.write(GSON.toJson(row));
            entitiesOut.write("\n");

            PlayerAcc matched = playerForEntity(playersByUuid, ent.id);
            if (matched != null) {
                matched.gameplayPositions = ent.gameplayPositions;
                matched.gameplayHeads = ent.gameplayHeads;
                matched.initialPositionCount = ent.initialPositionCount;
                matched.initialHeadCount = ent.initialHeadCount;
                matched.gameplayPositionCount = ent.gameplayPositionCount;
                matched.gameplayHeadCount = ent.gameplayHeadCount;
                matched.lastInitialPosition = ent.lastInitialPosition;
                matched.lastInitialHead = ent.lastInitialHead;
            }
        }

        for (PlayerAcc player : playersByUuid.values()) {
            playerJson.add(player.toJson(recorderEntityId));
        }

        JsonObject manifest = new JsonObject();
        manifest.addProperty("format", FORMAT);
        manifest.addProperty("formatVersion", FORMAT_VERSION);
        manifest.addProperty("notReplayModFormat", true);
        manifest.addProperty("extractorVersion", EXTRACTOR_VERSION);
        manifest.addProperty("replayStudioCommit", REPLAYSTUDIO_COMMIT);
        manifest.addProperty("minecraftDataCommit", MINECRAFT_DATA_COMMIT);
        manifest.addProperty("entitiesTable", "pc/1.20.5/entities.json (dataPaths 1.21.1 → entities)");
        manifest.addProperty("soundsTable", "pc/1.21.1/sounds.json");
        manifest.addProperty("inputSha256", sha256);
        manifest.addProperty("inputFileName", input.getName());
        manifest.addProperty("manualFieldDecode", decode121 ? "protocol_767" : "skipped_not_767");
        if (!decode121) {
            manifest.addProperty(
                    "manualFieldDecodeNote",
                    "체력, 사망, 애니메이션, 피격, 소리의 수동 해독은 프로토콜 767에서만 했습니다. 이 파일의 프로토콜이 달라 그 항목은 빠졌습니다."
            );
        }
        manifest.addProperty("headYawStoredFor", "players_only");
        manifest.addProperty("t0SamplesStored", "count_and_last_only");

        JsonObject metaJson = new JsonObject();
        metaJson.addProperty("singleplayer", meta.isSingleplayer());
        metaJson.addProperty("serverName", meta.getServerName());
        metaJson.addProperty("durationMs", meta.getDuration());
        metaJson.addProperty("dateEpochMs", meta.getDate());
        metaJson.addProperty("mcVersion", meta.getMcVersion());
        metaJson.addProperty("fileFormat", meta.getFileFormat());
        metaJson.addProperty("fileFormatVersion", meta.getFileFormatVersion());
        metaJson.addProperty("rawProtocol", meta.getRawProtocolVersion());
        metaJson.addProperty("protocolVersion", String.valueOf(meta.getProtocolVersion()));
        metaJson.addProperty("generator", meta.getGenerator());
        metaJson.addProperty("selfId", meta.getSelfId());
        metaJson.add("metadataPlayers", GSON.toJsonTree(meta.getPlayers()));
        if (dimension != null) {
            metaJson.addProperty("dimension", dimension);
        }
        if (viewDistance != null) {
            metaJson.addProperty("viewDistance", viewDistance);
        }
        if (simulationDistance != null) {
            metaJson.addProperty("simulationDistance", simulationDistance);
        }
        manifest.add("meta", metaJson);
        manifest.add("loginSuccess", login);

        JsonObject timeModel = new JsonObject();
        timeModel.addProperty("durationMs", meta.getDuration());
        timeModel.addProperty("packetsTotal", packets);
        timeModel.addProperty("packetsAtT0", packetsAtT0);
        timeModel.addProperty("packetsAfterT0", packets - packetsAtT0);
        timeModel.addProperty("lastPacketTimeMs", lastT);
        timeModel.addProperty("t0IsInitialState", true);
        timeModel.addProperty("note", T0_NOTE);
        timeModel.addProperty("unverified", T0_UNVERIFIED);
        manifest.add("timeModel", timeModel);
        manifest.add("counts", counts.toJson(ents.size(), unnamedModded));
        if (recorderUuid != null) {
            JsonObject recorder = new JsonObject();
            recorder.addProperty("name", recorderName);
            recorder.addProperty("uuid", recorderUuid);
            PlayerAcc recorderPlayer = playersByUuid.get(recorderUuid);
            if (recorderPlayer != null && recorderPlayer.entityId != null) {
                recorder.addProperty("entityId", recorderPlayer.entityId);
                recorder.addProperty("entityIdSource", recorderPlayer.entityIdSource);
            } else if (recorderEntityId != null) {
                recorder.addProperty("entityId", recorderEntityId);
                recorder.addProperty("entityIdSource", "join_game");
            } else {
                recorder.add("entityId", JsonNull.INSTANCE);
            }
            manifest.add("recorder", recorder);
        }
        manifest.add("errors", errors);
        manifest.addProperty("errorCount", errors.size());

        writePretty(new File(outDir, "manifest.json"), manifest);
        JsonObject playersFile = new JsonObject();
        playersFile.addProperty("format", "ai-cinematic-director.players");
        playersFile.addProperty("formatVersion", FORMAT_VERSION);
        playersFile.addProperty("notReplayModFormat", true);
        playersFile.addProperty("spanGrouping", "python");
        playersFile.add("players", playerJson);
        writePretty(new File(outDir, "players.json"), playersFile);

        JsonObject done = new JsonObject();
        done.addProperty("event", "done");
        done.addProperty("packets", packets);
        done.addProperty("errors", errors.size());
        done.addProperty("players", playersByUuid.size());
        System.out.println(GSON.toJson(done));
        System.out.flush();
        return errors.size() > 0 ? 3 : 0;
    }

    static void readSpawn(
            Packet packet,
            PacketType type,
            long t,
            Map<Integer, Ent> ents,
            Map<Integer, String> entityNames,
            Integer playerTypeId,
            BufferedWriter tracks
    ) throws Exception {
        Ent ent = new Ent();
        ent.experienceOrb = type == PacketType.SpawnExpOrb;
        try (Packet.Reader reader = packet.reader()) {
            ent.id = reader.readVarInt();
            if (!ent.experienceOrb) {
                ent.uuid = reader.readUUID().toString();
                ent.type = reader.readVarInt();
            }
        }
        Location loc = com.replaymod.replaystudio.protocol.packets.SpawnEntity.getLocation(packet);
        ent.x = loc.getX();
        ent.y = loc.getY();
        ent.z = loc.getZ();
        ent.yaw = loc.getYaw();
        ent.pitch = loc.getPitch();
        ent.headYaw = ent.yaw;
        ent.hasPosition = true;
        ent.spawned = true;
        ent.spawnT = t;
        Ent previous = ents.get(ent.id);
        if (previous != null) {
            ent.gameplayPositions = previous.gameplayPositions;
            ent.gameplayHeads = previous.gameplayHeads;
            ent.initialPositionCount = previous.initialPositionCount;
            ent.gameplayPositionCount = previous.gameplayPositionCount;
            ent.initialHeadCount = previous.initialHeadCount;
            ent.gameplayHeadCount = previous.gameplayHeadCount;
        }
        ents.put(ent.id, ent);
        recordMotion(ent, t, "spawn", true, tracks, playerTypeId, null, null);
        // entityNames is used later when writing the entity row. Touch the map so an unused warning stays quiet.
        if (ent.type >= 0) {
            entityNames.get(ent.type);
        }
    }

    static void applyRecorderPosition(
            Map<Integer, Ent> ents,
            int recorderEntityId,
            PacketPlayerPositionRotation pos,
            long t,
            BufferedWriter tracks,
            Integer playerTypeId,
            Map<String, PlayerAcc> playersByUuid
    ) throws Exception {
        Ent ent = ent(ents, recorderEntityId);
        // PositionUpdateRelatives in protocol.json: bits x, y, z, yaw, pitch. Set = add to the current value.
        int flags = pos.flags;
        if ((flags & 0x01) != 0) ent.x += pos.x; else ent.x = pos.x;
        if ((flags & 0x02) != 0) ent.y += pos.y; else ent.y = pos.y;
        if ((flags & 0x04) != 0) ent.z += pos.z; else ent.z = pos.z;
        if ((flags & 0x08) != 0) ent.yaw += pos.yaw; else ent.yaw = pos.yaw;
        if ((flags & 0x10) != 0) ent.pitch += pos.pitch; else ent.pitch = pos.pitch;
        ent.hasPosition = true;
        JsonObject sample = motionSample(ent, t, "PlayerPositionRotation");
        sample.addProperty("flags", flags);
        sample.addProperty("relativeEncoding", "protocol_position_update_relatives");
        storeMotion(ent, t, sample, true, tracks);
    }

    static void recordMotion(
            Ent ent,
            long t,
            String source,
            boolean includesPosition,
            BufferedWriter tracks,
            Integer playerTypeId,
            Map<String, PlayerAcc> playersByUuid,
            Integer recorderEntityId
    ) throws Exception {
        JsonObject sample = motionSample(ent, t, source);
        sample.addProperty("includesPosition", includesPosition);
        storeMotion(ent, t, sample, includesPosition, tracks);
    }

    static void storeMotion(Ent ent, long t, JsonObject sample, boolean includesPosition, BufferedWriter tracks) throws Exception {
        if (!includesPosition) {
            return;
        }
        if (t <= 0) {
            ent.initialPositionCount++;
            ent.lastInitialPosition = sample;
            return;
        }
        ent.gameplayPositionCount++;
        ent.gameplayPositions.add(sample);
        writeTrack(tracks, ent.id, sample, "position");
    }

    static void recordHead(
            Ent ent,
            long t,
            BufferedWriter tracks,
            Integer playerTypeId,
            Map<String, PlayerAcc> playersByUuid,
            Integer recorderEntityId
    ) throws Exception {
        boolean player = isPlayerEntity(ent, playerTypeId, playersByUuid, recorderEntityId);
        if (t <= 0) {
            if (player) {
                ent.initialHeadCount++;
                JsonObject sample = new JsonObject();
                sample.addProperty("t", t);
                sample.addProperty("headYaw", ent.headYaw);
                sample.addProperty("source", "EntityHeadLook");
                ent.lastInitialHead = sample;
            }
            return;
        }
        if (!player) {
            return;
        }
        ent.gameplayHeadCount++;
        JsonObject sample = new JsonObject();
        sample.addProperty("t", t);
        sample.addProperty("headYaw", ent.headYaw);
        sample.addProperty("source", "EntityHeadLook");
        ent.gameplayHeads.add(sample);
        writeTrack(tracks, ent.id, sample, "head");
    }

    static boolean isPlayerEntity(Ent ent, Integer playerTypeId, Map<String, PlayerAcc> players, Integer recorderEntityId) {
        if (recorderEntityId != null && ent.id == recorderEntityId) {
            return true;
        }
        if (playerTypeId != null && ent.spawned && ent.type == playerTypeId) {
            return true;
        }
        if (players != null && ent.uuid != null && players.containsKey(ent.uuid)) {
            return true;
        }
        return false;
    }

    static void linkSpawnedPlayers(
            Map<Integer, Ent> ents,
            Map<String, PlayerAcc> players,
            Integer playerTypeId,
            String recorderUuid,
            Integer recorderEntityId
    ) {
        if (recorderUuid != null && recorderEntityId != null) {
            PlayerAcc recorder = players.get(recorderUuid);
            if (recorder != null && recorder.entityId == null) {
                recorder.entityId = recorderEntityId;
                recorder.entityIdSource = "join_game";
            }
        }
        for (Ent ent : ents.values()) {
            if (ent.uuid == null) {
                continue;
            }
            PlayerAcc known = players.get(ent.uuid);
            boolean typedPlayer = playerTypeId != null && ent.spawned && ent.type == playerTypeId;
            if (known == null && typedPlayer) {
                known = touchPlayer(players, ent.uuid, null, ent.uuid.equals(recorderUuid));
                known.fromSpawnOnly = true;
            }
            if (known == null) {
                continue;
            }
            known.spawnEntityId = ent.id;
            if (known.recorder && recorderEntityId != null) {
                known.entityId = recorderEntityId;
                if (recorderEntityId.intValue() == ent.id) {
                    known.entityIdSource = "join_game+spawn_uuid";
                } else {
                    known.entityIdSource = "join_game";
                    known.entityIdNote = "스폰 패킷의 엔티티 번호는 " + ent.id + " 이고, 접속 패킷의 번호는 " + recorderEntityId + " 입니다. 녹화한 사람은 접속 패킷 번호를 씁니다.";
                }
            } else if (known.entityId == null) {
                known.entityId = ent.id;
                known.entityIdSource = "spawn_uuid";
            }
        }
        if (recorderUuid != null) {
            PlayerAcc recorder = players.get(recorderUuid);
            if (recorder != null) {
                recorder.recorder = true;
                recorder.role = "recorder";
                if (recorder.entityId == null && recorderEntityId != null) {
                    recorder.entityId = recorderEntityId;
                    recorder.entityIdSource = "join_game";
                }
            }
        }
    }

    static PlayerAcc playerForEntity(Map<String, PlayerAcc> players, int entityId) {
        PlayerAcc found = null;
        for (PlayerAcc player : players.values()) {
            if (player.entityId != null && player.entityId == entityId) {
                found = player;
            }
        }
        return found;
    }

    static PlayerAcc touchPlayer(Map<String, PlayerAcc> players, String uuid, String name, boolean recorder) {
        PlayerAcc player = players.get(uuid);
        if (player == null) {
            player = new PlayerAcc();
            player.uuid = uuid;
            players.put(uuid, player);
        }
        if (name != null && !"null".equals(name)) {
            player.name = name;
        }
        if (recorder) {
            player.recorder = true;
            player.role = "recorder";
        }
        return player;
    }

    static JsonObject readSound(Packet packet, PacketType type, long t, Map<Integer, String> soundNames) throws Exception {
        JsonObject event = baseEvent(t, "sound");
        event.addProperty("placement", type == PacketType.PlaySound ? "positional" : "entity");
        try (Packet.Reader reader = packet.reader()) {
            int holder = reader.readVarInt();
            if (holder == 0) {
                event.addProperty("soundName", reader.readString());
                event.addProperty("soundNameSource", "packet");
                if (reader.readBoolean()) {
                    reader.readFloat();
                }
            } else {
                // minecraft-data sounds.json ids are 1..1611 and match the transmitted
                // varint (Phase 0: the sent value is the id). 0 would have been an inline
                // name. The 0-based registry index is that id minus 1; names are not
                // looked up with the 0-based index, or footsteps on this replay become
                // block.grass.place instead of block.grass.step.
                event.addProperty("soundId", holder);
                event.addProperty("registryIndex", holder - 1);
                String vanilla = soundNames.get(holder);
                if (vanilla != null) {
                    event.addProperty("soundName", vanilla);
                    event.addProperty("soundNameSource", "minecraft-data");
                } else {
                    event.add("soundName", JsonNull.INSTANCE);
                    event.addProperty("soundNameSource", "unnamed");
                }
            }
            event.addProperty("category", reader.readVarInt());
            if (type == PacketType.PlaySound) {
                event.addProperty("x", reader.readInt() / 8.0);
                event.addProperty("y", reader.readInt() / 8.0);
                event.addProperty("z", reader.readInt() / 8.0);
                event.addProperty("coordinateScale", "fixed_point_1_8");
            } else {
                event.addProperty("entityId", reader.readVarInt());
            }
            event.addProperty("volume", reader.readFloat());
            event.addProperty("pitch", reader.readFloat());
        }
        return event;
    }

    static JsonObject eventAnimation(long t, int entityId, int animation) {
        JsonObject event = baseEvent(t, "animation");
        event.addProperty("entityId", entityId);
        event.addProperty("animation", animation);
        event.addProperty("source", "animate");
        return event;
    }

    static void writeEvent(BufferedWriter out, Counts counts, long t, String bucket, JsonObject event) throws Exception {
        boolean initial = t <= 0;
        event.addProperty("timeClass", initial ? "initial_state" : "gameplay");
        counts.add(bucket, initial);
        if (!initial) {
            out.write(GSON.toJson(event));
            out.write("\n");
        }
    }

    static JsonObject baseEvent(long t, String kind) {
        JsonObject event = new JsonObject();
        event.addProperty("t", t);
        event.addProperty("kind", kind);
        return event;
    }

    static JsonObject motionSample(Ent ent, long t, String source) {
        JsonObject sample = new JsonObject();
        sample.addProperty("t", t);
        sample.addProperty("x", ent.x);
        sample.addProperty("y", ent.y);
        sample.addProperty("z", ent.z);
        sample.addProperty("yaw", ent.yaw);
        sample.addProperty("pitch", ent.pitch);
        sample.addProperty("headYaw", ent.headYaw);
        sample.addProperty("source", source);
        return sample;
    }

    static void writeTrack(BufferedWriter tracks, int entityId, JsonObject sample, String kind) throws Exception {
        JsonObject row = new JsonObject();
        row.addProperty("entityId", entityId);
        row.addProperty("kind", kind);
        for (Map.Entry<String, com.google.gson.JsonElement> entry : sample.entrySet()) {
            row.add(entry.getKey(), entry.getValue());
        }
        tracks.write(GSON.toJson(row));
        tracks.write("\n");
    }

    static Ent ent(Map<Integer, Ent> ents, int id) {
        Ent ent = ents.get(id);
        if (ent == null) {
            ent = new Ent();
            ent.id = id;
            ents.put(id, ent);
        }
        return ent;
    }

    static void progress(long packets, long t) {
        JsonObject event = new JsonObject();
        event.addProperty("event", "progress");
        event.addProperty("packets", packets);
        event.addProperty("packetTimeMs", t);
        System.out.println(GSON.toJson(event));
        System.out.flush();
    }

    static Map<Integer, String> loadIdName(File file) throws Exception {
        Map<Integer, String> map = new HashMap<Integer, String>();
        JsonArray array = new JsonParser().parse(new InputStreamReader(new FileInputStream(file), StandardCharsets.UTF_8)).getAsJsonArray();
        for (com.google.gson.JsonElement element : array) {
            JsonObject object = element.getAsJsonObject();
            if (object.has("id") && object.has("name") && !object.get("name").isJsonNull()) {
                map.put(object.get("id").getAsInt(), object.get("name").getAsString());
            }
        }
        return map;
    }

    static String sha256(File file) throws Exception {
        MessageDigest digest = MessageDigest.getInstance("SHA-256");
        byte[] buffer = new byte[1024 * 1024];
        try (FileInputStream in = new FileInputStream(file)) {
            int read;
            while ((read = in.read(buffer)) > 0) {
                digest.update(buffer, 0, read);
            }
        }
        byte[] hash = digest.digest();
        StringBuilder builder = new StringBuilder(hash.length * 2);
        for (byte value : hash) {
            builder.append(String.format("%02x", value));
        }
        return builder.toString();
    }

    static String viaPlayName(int id) {
        ClientboundPackets1_21[] values = ClientboundPackets1_21.values();
        if (id >= 0 && id < values.length) {
            return values[id].name();
        }
        return null;
    }

    static Object field(Object target, String name) throws Exception {
        Field found = target.getClass().getDeclaredField(name);
        found.setAccessible(true);
        return found.get(target);
    }

    static Map<String, String> parseArgs(String[] args) {
        Map<String, String> out = new HashMap<String, String>();
        for (int i = 0; i < args.length; i++) {
            if (!args[i].startsWith("--") || i + 1 >= args.length) {
                continue;
            }
            out.put(args[i].substring(2), args[++i]);
        }
        for (String key : new String[]{"input", "output", "entities", "sounds"}) {
            if (!out.containsKey(key)) {
                System.err.println("필요한 인자: --" + key);
                System.exit(2);
            }
        }
        return out;
    }

    static BufferedWriter writer(File file) throws Exception {
        return new BufferedWriter(new OutputStreamWriter(Files.newOutputStream(file.toPath()), StandardCharsets.UTF_8));
    }

    static void writePretty(File file, JsonObject json) throws Exception {
        try (Writer writer = writer(file)) {
            writer.write(PRETTY.toJson(json));
            writer.write("\n");
        }
    }

    static void deleteTree(File file) {
        if (file == null || !file.exists()) {
            return;
        }
        File[] children = file.listFiles();
        if (children != null) {
            for (File child : children) {
                deleteTree(child);
            }
        }
        file.delete();
    }

    static class Ent {
        int id;
        String uuid;
        int type = -1;
        boolean experienceOrb;
        boolean spawned;
        long spawnT = -1;
        long despawnT = -1;
        boolean despawnInitial;
        double x;
        double y;
        double z;
        float yaw;
        float pitch;
        float headYaw;
        boolean hasPosition;
        int initialPositionCount;
        int gameplayPositionCount;
        int initialHeadCount;
        int gameplayHeadCount;
        JsonObject lastInitialPosition;
        JsonObject lastInitialHead;
        JsonArray gameplayPositions = new JsonArray();
        JsonArray gameplayHeads = new JsonArray();
    }

    static class PlayerAcc {
        String uuid;
        String name;
        Integer entityId;
        Integer spawnEntityId;
        String entityIdSource;
        String entityIdNote;
        boolean recorder;
        boolean sawPlayerInfo;
        boolean fromSpawnOnly;
        String role = "other";
        Integer gamemodeFromPlayerInfo;
        int initialPositionCount;
        int gameplayPositionCount;
        int initialHeadCount;
        int gameplayHeadCount;
        JsonObject lastInitialPosition;
        JsonObject lastInitialHead;
        JsonArray gameplayPositions = new JsonArray();
        JsonArray gameplayHeads = new JsonArray();

        JsonObject toJson(Integer recorderEntityId) {
            JsonObject object = new JsonObject();
            object.addProperty("role", recorder ? "recorder" : "other");
            if (name != null) {
                object.addProperty("name", name);
            } else {
                object.add("name", JsonNull.INSTANCE);
            }
            object.addProperty("uuid", uuid);
            if (entityId != null) {
                object.addProperty("entityId", entityId);
            } else {
                object.add("entityId", JsonNull.INSTANCE);
            }
            if (entityIdSource != null) {
                object.addProperty("entityIdSource", entityIdSource);
            } else {
                object.add("entityIdSource", JsonNull.INSTANCE);
            }
            if (spawnEntityId != null) {
                object.addProperty("spawnEntityId", spawnEntityId);
            }
            if (entityIdNote != null) {
                object.addProperty("entityIdNote", entityIdNote);
            }
            object.addProperty("nameRecorded", name != null);
            object.addProperty("listedInPlayerInfo", sawPlayerInfo);
            object.addProperty("fromSpawnOnly", fromSpawnOnly);
            if (gamemodeFromPlayerInfo != null) {
                object.addProperty("gamemodeFromPlayerInfo", gamemodeFromPlayerInfo);
            }
            JsonObject initial = new JsonObject();
            initial.addProperty("positionSampleCount", initialPositionCount);
            initial.addProperty("headSampleCount", initialHeadCount);
            if (lastInitialPosition != null) {
                initial.add("lastPosition", lastInitialPosition);
            } else {
                initial.add("lastPosition", JsonNull.INSTANCE);
            }
            if (lastInitialHead != null) {
                initial.add("lastHead", lastInitialHead);
            }
            object.add("initialState", initial);
            object.add("positionSamples", gameplayPositions);
            object.add("headSamples", gameplayHeads);
            object.addProperty("gameplayPositionCount", gameplayPositionCount);
            object.addProperty("gameplayHeadCount", gameplayHeadCount);
            return object;
        }
    }

    static class Counts {
        Map<String, Integer> gameplay = new LinkedHashMap<String, Integer>();
        Map<String, Integer> initial = new LinkedHashMap<String, Integer>();

        Counts() {
            for (String key : new String[]{"health", "death", "combat", "animation", "hurtAnimation", "damageEvent", "sound", "blockChange"}) {
                gameplay.put(key, 0);
                initial.put(key, 0);
            }
        }

        void add(String key, boolean atT0) {
            Map<String, Integer> target = atT0 ? initial : gameplay;
            target.put(key, target.get(key) + 1);
        }

        JsonObject toJson(int entities, int unnamedModded) {
            JsonObject object = new JsonObject();
            object.addProperty("entities", entities);
            object.addProperty("moddedEntitiesUnnamed", unnamedModded);
            object.add("gameplay", GSON.toJsonTree(gameplay));
            object.add("initialState", GSON.toJsonTree(initial));
            return object;
        }
    }
}
