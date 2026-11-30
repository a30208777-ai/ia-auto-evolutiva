package br.vl.vampirismo;

import io.papermc.paper.datacomponent.DataComponentTypes;
import io.papermc.paper.datacomponent.item.Consumable;
import io.papermc.paper.datacomponent.item.FoodProperties;
import net.kyori.adventure.text.Component;
import net.kyori.adventure.text.format.TextDecoration;
import net.kyori.adventure.text.serializer.legacy.LegacyComponentSerializer;
import org.bukkit.Material;
import org.bukkit.NamespacedKey;
import org.bukkit.inventory.ItemStack;
import org.bukkit.persistence.PersistentDataType;

/** Itens customizados "vl:*": item vanilla + marca no PersistentDataContainer. */
public final class Itens {
    public static final String ALHO = "alho";
    private static final LegacyComponentSerializer LEGACY = LegacyComponentSerializer.legacySection();

    private final NamespacedKey chaveId;
    private final boolean usarTexturas;

    public Itens(VampirismoPlugin plugin, boolean usarTexturas) {
        this.chaveId = new NamespacedKey(plugin, "id");
        this.usarTexturas = usarTexturas;
    }

    public static Component texto(String legado) {
        return LEGACY.deserialize(legado).decoration(TextDecoration.ITALIC, false);
    }

    /** Devolve o id "vl" do item (ex.: "amuleto_vampiro", "alho") ou null. */
    public String idDe(ItemStack it) {
        if (it == null || it.getType().isAir() || !it.hasItemMeta()) return null;
        return it.getItemMeta().getPersistentDataContainer().get(chaveId, PersistentDataType.STRING);
    }

    public ItemStack amuleto(Raca r) {
        ItemStack it = new ItemStack(r.base);
        it.editMeta(m -> {
            m.itemName(texto(r.nomeItem));
            m.setMaxStackSize(1);
            m.getPersistentDataContainer().set(chaveId, PersistentDataType.STRING, r.itemId);
            if (usarTexturas) m.setItemModel(new NamespacedKey("vl", r.itemId));
        });
        return it;
    }

    @SuppressWarnings("UnstableApiUsage")
    public ItemStack alho(int qtd) {
        ItemStack it = new ItemStack(Material.BAKED_POTATO, qtd);
        it.editMeta(m -> {
            m.itemName(texto("§fAlho"));
            m.setMaxStackSize(64);
            m.getPersistentDataContainer().set(chaveId, PersistentDataType.STRING, ALHO);
            if (usarTexturas) m.setItemModel(new NamespacedKey("vl", ALHO));
        });
        // Bedrock: nutrition 2, saturation_modifier 0.3, can_always_eat, use_duration 1.6s
        it.setData(DataComponentTypes.FOOD, FoodProperties.food()
                .nutrition(2).saturation(1.2f).canAlwaysEat(true).build());
        it.setData(DataComponentTypes.CONSUMABLE, Consumable.consumable()
                .consumeSeconds(1.6f).build());
        return it;
    }
}
