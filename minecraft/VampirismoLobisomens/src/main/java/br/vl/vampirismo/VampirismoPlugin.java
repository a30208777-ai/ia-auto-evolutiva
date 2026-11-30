package br.vl.vampirismo;

import org.bukkit.Bukkit;
import org.bukkit.Material;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.block.Action;
import org.bukkit.event.inventory.PrepareItemCraftEvent;
import org.bukkit.event.player.PlayerInteractEntityEvent;
import org.bukkit.event.player.PlayerInteractEvent;
import org.bukkit.inventory.EquipmentSlot;
import org.bukkit.inventory.ItemStack;
import org.bukkit.inventory.PlayerInventory;
import org.bukkit.plugin.java.JavaPlugin;
import org.bukkit.potion.PotionEffect;
import org.bukkit.potion.PotionEffectType;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ThreadLocalRandom;

public final class VampirismoPlugin extends JavaPlugin implements Listener {

    private static final List<Material> ITENS_HUMANO = List.of(
            Material.BREAD, Material.COOKED_BEEF, Material.TORCH, Material.ARROW,
            Material.IRON_PICKAXE, Material.WATER_BUCKET, Material.OAK_PLANKS,
            Material.DIAMOND, Material.GOLDEN_APPLE, Material.APPLE, Material.STICK);

    private Itens itens;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        itens = new Itens(this, getConfig().getBoolean("pacote-de-texturas", false));
        Bukkit.getPluginManager().registerEvents(this, this);
        Bukkit.getScheduler().runTaskTimer(this, this::loop, 20L, 20L);
    }

    // ===== Raça =====

    private Raca getRaca(Player p) {
        for (String t : p.getScoreboardTags()) {
            Raca r = Raca.porTag(t);
            if (r != null) return r;
        }
        return null;
    }

    private void dar(Player p, ItemStack it) {
        // O que não couber no inventário cai no chão, aos pés do jogador.
        p.getInventory().addItem(it).values()
                .forEach(resto -> p.getWorld().dropItemNaturally(p.getLocation(), resto));
    }

    private void dar(Player p, Material m, int qtd, String nome) {
        ItemStack it = new ItemStack(m, qtd);
        if (nome != null) it.editMeta(meta -> meta.customName(Itens.texto(nome)));
        dar(p, it);
    }

    private void limparItensDeEscolha(Player p) {
        PlayerInventory inv = p.getInventory();
        for (int i = 0; i < inv.getSize(); i++) {
            String id = itens.idDe(inv.getItem(i));
            if (id != null && Raca.porItemId(id) != null) inv.setItem(i, null);
        }
    }

    private void setRaca(Player p, Raca raca) {
        for (Raca r : Raca.values()) p.removeScoreboardTag(r.tag);
        p.addScoreboardTag(raca.tag);
        limparItensDeEscolha(p);
        p.sendMessage(Itens.texto("§aSua raça agora é: §l" + raca.nome));
    }

    /** Kit de cada raça (dado uma vez por raça, também funciona com /tag). */
    private void darKit(Player p, Raca raca) {
        String marca = "kit_" + raca.tag;
        if (p.getScoreboardTags().contains(marca)) return;
        p.addScoreboardTag(marca);
        ThreadLocalRandom rnd = ThreadLocalRandom.current();
        switch (raca) {
            case HUMANO -> {
                List<Material> sorteio = new ArrayList<>(ITENS_HUMANO);
                Collections.shuffle(sorteio, rnd);
                for (Material m : sorteio.subList(0, 3)) dar(p, m, 1 + rnd.nextInt(3), null);
                p.sendMessage(Itens.texto("§aKit aleatório de humano recebido!"));
            }
            case CVAMPIRO -> {
                dar(p, Material.WOODEN_SWORD, 1, "§6Espada de Madeira");
                dar(p, itens.alho(5));
                p.sendMessage(Itens.texto("§6Você recebeu espada de madeira e alho!"));
            }
            case CLOBISOMEM -> {
                dar(p, Material.IRON_SWORD, 1, "§7Espada de Ferro");
                p.sendMessage(Itens.texto("§7Você recebeu uma espada de ferro!"));
            }
            case BRUXO -> {
                dar(p, Material.STICK, 1, "§5Varinha Mágica");
                dar(p, Material.ENDER_PEARL, 3, null);
                dar(p, Material.GLOWSTONE_DUST, 8, null);
                dar(p, Material.REDSTONE, 8, null);
                p.sendMessage(Itens.texto("§5Você recebeu os itens de um bruxo!"));
            }
            case ANJO -> {
                dar(p, Material.GOLDEN_SWORD, 1, "§eEspada Sagrada");
                dar(p, Material.GOLDEN_APPLE, 3, null);
                p.sendMessage(Itens.texto("§bVocê recebeu a bênção de um anjo!"));
            }
            case DEMONIO -> {
                dar(p, Material.IRON_AXE, 1, "§cMachado Infernal");
                dar(p, Material.FLINT_AND_STEEL, 1, null);
                p.sendMessage(Itens.texto("§4Você recebeu as armas de um demônio!"));
            }
            default -> { }
        }
    }

    // ===== Eventos =====

    /** Usar (clique direito) o item de escolha define a raça. */
    @EventHandler(ignoreCancelled = false)
    public void aoUsar(PlayerInteractEvent ev) {
        if (ev.getAction() != Action.RIGHT_CLICK_AIR && ev.getAction() != Action.RIGHT_CLICK_BLOCK) return;
        String id = itens.idDe(ev.getItem());
        if (id == null) return;
        Raca raca = Raca.porItemId(id);
        if (raca == null) {
            // Alho: deixa comer, mas não interage com blocos (baús, placas...).
            if (ev.getAction() == Action.RIGHT_CLICK_BLOCK) ev.setUseInteractedBlock(org.bukkit.event.Event.Result.DENY);
            return;
        }
        ev.setCancelled(true);
        if (ev.getHand() != EquipmentSlot.HAND && ev.getHand() != EquipmentSlot.OFF_HAND) return;
        Player p = ev.getPlayer();
        Bukkit.getScheduler().runTask(this, () -> setRaca(p, raca));
    }

    /** Amuletos não servem para domar lobos, tingir ovelhas etc. */
    @EventHandler
    public void aoUsarEmEntidade(PlayerInteractEntityEvent ev) {
        ItemStack mao = ev.getPlayer().getInventory().getItem(ev.getHand());
        if (itens.idDe(mao) != null) ev.setCancelled(true);
    }

    /** Itens do mod não podem ser usados como ingrediente de craft. */
    @EventHandler
    public void aoPrepararCraft(PrepareItemCraftEvent ev) {
        for (ItemStack it : ev.getInventory().getMatrix()) {
            if (itens.idDe(it) != null) {
                ev.getInventory().setResult(null);
                return;
            }
        }
    }

    private boolean segurandoAlho(Player p) {
        return Itens.ALHO.equals(itens.idDe(p.getInventory().getItemInMainHand()));
    }

    // ===== Loop principal (a cada 1 s) =====

    private static void efeito(Player p, PotionEffectType tipo, int ticks, int nivel) {
        p.addPotionEffect(new PotionEffect(tipo, ticks, nivel, false, false));
    }

    private void loop() {
        for (Player p : Bukkit.getOnlinePlayers()) {
            long t = p.getWorld().getTime();
            boolean noite = t >= 13000 && t < 23000;
            Raca raca = getRaca(p);

            // Sem raça: entrega os itens de escolha uma única vez
            if (raca == null) {
                if (!p.getScoreboardTags().contains("recebeu_escolha")) {
                    p.addScoreboardTag("recebeu_escolha");
                    for (Raca r : Raca.values()) dar(p, itens.amuleto(r));
                    p.sendMessage(Itens.texto("§e§lEscolha sua raça! §r§eSegure um item e use (clique direito) para escolher."));
                }
                continue;
            }

            darKit(p, raca);

            switch (raca) {
                case VAMPIRO -> {
                    if (noite) {
                        efeito(p, PotionEffectType.STRENGTH, 60, 0);
                        efeito(p, PotionEffectType.SPEED, 60, 0);
                        efeito(p, PotionEffectType.NIGHT_VISION, 260, 0);
                    } else {
                        efeito(p, PotionEffectType.WEAKNESS, 60, 0);
                    }
                    if (segurandoAlho(p)) {
                        efeito(p, PotionEffectType.NAUSEA, 100, 0);
                        efeito(p, PotionEffectType.SLOWNESS, 60, 1);
                    }
                }
                case LOBISOMEM -> {
                    if (noite) {
                        efeito(p, PotionEffectType.STRENGTH, 60, 1);
                        efeito(p, PotionEffectType.SPEED, 60, 1);
                        efeito(p, PotionEffectType.JUMP_BOOST, 60, 1);
                        efeito(p, PotionEffectType.RESISTANCE, 60, 0);
                    }
                }
                case CVAMPIRO, CLOBISOMEM -> efeito(p, PotionEffectType.RESISTANCE, 60, 0);
                case BRUXO -> {
                    efeito(p, PotionEffectType.WATER_BREATHING, 60, 0);
                    efeito(p, PotionEffectType.HASTE, 60, 0);
                    if (noite) efeito(p, PotionEffectType.REGENERATION, 60, 0);
                }
                case HIBRIDO -> {
                    if (noite) {
                        efeito(p, PotionEffectType.STRENGTH, 60, 1);
                        efeito(p, PotionEffectType.SPEED, 60, 1);
                        efeito(p, PotionEffectType.NIGHT_VISION, 260, 0);
                        efeito(p, PotionEffectType.JUMP_BOOST, 60, 0);
                    } else {
                        efeito(p, PotionEffectType.WEAKNESS, 60, 0);
                        efeito(p, PotionEffectType.SLOWNESS, 60, 0);
                    }
                    if (segurandoAlho(p)) efeito(p, PotionEffectType.NAUSEA, 100, 0);
                }
                case ANJO -> {
                    efeito(p, PotionEffectType.SLOW_FALLING, 60, 0);
                    efeito(p, PotionEffectType.JUMP_BOOST, 60, 1);
                    if (!noite) efeito(p, PotionEffectType.REGENERATION, 60, 0);
                }
                case DEMONIO -> {
                    efeito(p, PotionEffectType.FIRE_RESISTANCE, 60, 0);
                    efeito(p, PotionEffectType.STRENGTH, 60, 0);
                    if (noite) efeito(p, PotionEffectType.SPEED, 60, 0);
                }
                default -> { }
            }
        }
    }

    // ===== /raca =====

    @Override
    public boolean onCommand(CommandSender s, Command cmd, String label, String[] args) {
        if (args.length == 0) {
            if (!(s instanceof Player p)) {
                s.sendMessage("Uso: /raca resetar <jogador>");
                return true;
            }
            Raca r = getRaca(p);
            p.sendMessage(Itens.texto(r == null ? "§eVocê ainda não escolheu uma raça." : "§aSua raça: §l" + r.nome));
            return true;
        }
        if (!args[0].equalsIgnoreCase("resetar")) return false;
        if (!s.hasPermission("vl.admin")) {
            s.sendMessage(Itens.texto("§cSem permissão."));
            return true;
        }
        Player alvo = args.length >= 2 ? Bukkit.getPlayerExact(args[1]) : (s instanceof Player p ? p : null);
        if (alvo == null) {
            s.sendMessage(Itens.texto("§cJogador não encontrado."));
            return true;
        }
        // Remove raça e marcas: no próximo segundo ele recebe os itens de escolha de novo.
        for (Raca r : Raca.values()) {
            alvo.removeScoreboardTag(r.tag);
            alvo.removeScoreboardTag("kit_" + r.tag);
        }
        alvo.removeScoreboardTag("recebeu_escolha");
        s.sendMessage(Itens.texto("§aRaça de " + alvo.getName() + " resetada."));
        return true;
    }

    @Override
    public List<String> onTabComplete(CommandSender s, Command cmd, String label, String[] args) {
        if (args.length == 1) return List.of("resetar");
        if (args.length == 2) return null; // nomes de jogadores
        return List.of();
    }
}
